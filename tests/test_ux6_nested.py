"""UX6.3 (DT-011, DT-012): nested JSON and XML cells.

Expected tables are written out in plain Python from the synthetic files below, never read back from the code under test.
Rules: a JSON object is a Record cell and an array a List cell (Power Query, from docs, not measured); an XML file loads
the way Xml.Tables shapes it (attribute columns, Element:Text, repeated children as a Table column; measured answers
tests/pq_xml_tables_answers.json).
"""

from __future__ import annotations

import json
from decimal import Decimal

import pytest

from analytics_studio.file_import import FileImportError, parse_file
from analytics_studio.power_query_values import (
    cell_to_text,
    is_supported_cell_value,
    nested_kind,
)
from analytics_studio.transformations import infer_column_types


def _write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def _plain(value):
    """A nested cell as plain Python (dict / list), for comparison."""
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    return value


def test_json_nested_object_is_a_record_column(tmp_path):
    records = [{"id": i + 1, "name": f"cust{i + 1}", "address": {"city": f"City{i + 1}", "zip": 1000 + i}} for i in range(4)]
    candidate = parse_file(_write(tmp_path, "c16.json", json.dumps(records)))
    assert candidate.headers == ["id", "name", "address"]
    assert len(candidate.rows) == 4
    for row, record in zip(candidate.rows, records):
        assert nested_kind(row["address"]) == "Record"
        assert _plain(row["address"]) == record["address"]
        assert row["id"] == record["id"]


def test_json_nested_array_is_a_list_column_and_only_top_level_is_expanded(tmp_path):
    payload = '[{"id":1,"tags":["a","b"],"deep":{"inner":{"x":1},"list":[{"k":2}]}},{"id":2,"tags":[],"deep":null}]'
    candidate = parse_file(_write(tmp_path, "list.json", payload))
    assert candidate.headers == ["id", "tags", "deep"]
    first, second = candidate.rows
    assert nested_kind(first["tags"]) == "List" and _plain(first["tags"]) == ["a", "b"]
    assert nested_kind(second["tags"]) == "List" and _plain(second["tags"]) == []
    assert nested_kind(first["deep"]) == "Record"
    assert nested_kind(first["deep"]["inner"]) == "Record"
    assert nested_kind(first["deep"]["list"]) == "List"
    assert second["deep"] is None


def test_json_numbers_inside_nested_cells_keep_decimal(tmp_path):
    candidate = parse_file(_write(tmp_path, "num.json", '[{"a":{"p":1.5,"q":2}}]'))
    cell = candidate.rows[0]["a"]
    assert cell["p"] == Decimal("1.5") and cell["q"] == 2 and is_supported_cell_value(cell)


def test_nested_column_type_is_any_and_text_boundary_is_the_kind_word(tmp_path):
    candidate = parse_file(_write(tmp_path, "t.json", '[{"id":1,"r":{"a":1},"l":[1]}]'))
    types = infer_column_types(candidate.headers, candidate.rows, import_rules=2)
    assert types["r"] == "any" and types["l"] == "any" and types["id"] != "any"
    assert cell_to_text(candidate.rows[0]["r"]) == "[Record]"
    assert cell_to_text(candidate.rows[0]["l"]) == "[List]"


def test_flat_json_is_unchanged(tmp_path):
    records = [{"id": i + 1, "name": f"cust{i + 1}", "amount": (i + 1) * 2.5, "active": i % 2 == 0} for i in range(6)]
    candidate = parse_file(_write(tmp_path, "flat.json", json.dumps(records)))
    assert candidate.headers == ["id", "name", "amount", "active"]
    assert [dict(row) for row in candidate.rows] == [
        {"id": r["id"], "name": r["name"], "amount": Decimal(str(r["amount"])), "active": r["active"]} for r in records
    ]


def test_json_too_deep_nesting_is_refused_with_an_import_error(tmp_path):
    deep = "[{\"a\":" + "[" * 200 + "1" + "]" * 200 + "}]"
    with pytest.raises(FileImportError):
        parse_file(_write(tmp_path, "deep.json", deep))


def test_xml_attribute_and_repeated_elements_load(tmp_path):
    xml = "<orders>" + "".join(
        f'<order id="{i + 1}"><customer>cust{i + 1}</customer><item>a{i + 1}</item><item>b{i + 1}</item></order>'
        for i in range(4)
    ) + "</orders>"
    candidate = parse_file(_write(tmp_path, "c17.xml", xml))
    # Xml.Tables order: one column per child-name group, then the attribute columns (answers a08b_root_attr_children_T).
    assert candidate.headers == ["customer", "item", "Attribute:id"]
    assert len(candidate.rows) == 4
    for i, row in enumerate(candidate.rows, 1):
        assert row["customer"] == f"cust{i}"
        assert row["Attribute:id"] == str(i)
        assert nested_kind(row["item"]) == "Table"
        assert _plain(row["item"]) == [{"Element:Text": f"a{i}"}, {"Element:Text": f"b{i}"}]


def test_xml_nested_group_with_structure_is_a_table_with_union_columns(tmp_path):
    # answers a01_mixed_sibling_names_T: a nested table has the union of its instances' columns, null where absent.
    xml = "<r><rec><i><a>1</a><b>2</b></i><i><a>3</a><c>4</c></i></rec><rec><i><a>5</a></i></rec></r>"
    candidate = parse_file(_write(tmp_path, "u.xml", xml))
    assert candidate.headers == ["i"]
    first, second = candidate.rows
    assert _plain(first["i"]) == [{"a": "1", "b": "2", "c": None}, {"a": "3", "b": None, "c": "4"}]
    # one instance that has children is not a simple leaf: it is still a one-row Table (answers a05_deep5_single_T)
    assert nested_kind(second["i"]) == "Table" and _plain(second["i"]) == [{"a": "5"}]


def test_xml_attributes_only_record_and_deeper_nesting(tmp_path):
    xml = '<r><rec k="v1"><sub><x>1</x><x>2</x></sub></rec><rec k="v2"><sub><x>3</x><x>4</x></sub></rec></r>'
    candidate = parse_file(_write(tmp_path, "d.xml", xml))
    assert candidate.headers == ["sub", "Attribute:k"]
    assert [row["Attribute:k"] for row in candidate.rows] == ["v1", "v2"]
    assert _plain(candidate.rows[0]["sub"]) == [{"x": [{"Element:Text": "1"}, {"Element:Text": "2"}]}]
    assert _plain(candidate.rows[1]["sub"]) == [{"x": [{"Element:Text": "3"}, {"Element:Text": "4"}]}]


def test_flat_xml_is_unchanged(tmp_path):
    xml = "<rows>" + "".join(f"<row><name>n{i + 1}</name><qty>{i + 1}</qty></row>" for i in range(4)) + "</rows>"
    candidate = parse_file(_write(tmp_path, "flat.xml", xml))
    assert candidate.headers == ["name", "qty"]
    assert [dict(row) for row in candidate.rows] == [{"name": f"n{i + 1}", "qty": str(i + 1)} for i in range(4)]


def test_xml_irregular_records_and_mixed_content_still_refused(tmp_path):
    for name, xml in (
        ("irregular.xml", "<r><x><a>1</a></x><x><b>2</b></x></r>"),
        ("mixed.xml", "<r><x><a>1</a>tail</x></r>"),
    ):
        with pytest.raises(FileImportError):
            parse_file(_write(tmp_path, name, xml))
