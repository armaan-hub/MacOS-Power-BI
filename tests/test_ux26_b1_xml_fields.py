"""UX26.B1: XML records that leave a field out or add one. Power BI: tests/pq_xml_tables_answers.json a01."""

import json
from pathlib import Path

from analytics_studio.file_import import parse_file


def read(tmp_path, body):
    path = tmp_path / "a.xml"
    path.write_text(f"<r>{body}</r>", "utf-8")
    return parse_file(path)


def test_missing_and_later_fields_are_null(tmp_path):
    got = read(tmp_path, "<i><a>1</a><b>2</b></i><i><a>3</a><c>4</c></i>")
    assert got.headers == ["a", "b", "c"]
    assert [[row[n] for n in got.headers] for row in got.rows] == [["1", "2", None], ["3", None, "4"]]
    assert [list(row) for row in got.rows] == [["a", "b", "c"]] * 2


def test_other_order_of_the_same_fields(tmp_path):
    got = read(tmp_path, "<i><a>1</a><b>2</b></i><i><b>4</b><a>3</a></i>")
    assert got.headers == ["a", "b"]
    assert [[row["a"], row["b"]] for row in got.rows] == [["1", "2"], ["3", "4"]]


def test_record_without_fields_in_a_mixed_file(tmp_path):
    """s11b_hetero_rows_empty_T: T[a,Element:Text]{('1', null) ; (null, '')}."""
    saved = json.loads((Path(__file__).parent / "pq_xml_tables_answers.json").read_text("utf-8"))

    def cases(node):
        if isinstance(node, dict):
            if node.get("id") == "s11b_hetero_rows_empty_T":
                yield node
            node = list(node.values())
        if isinstance(node, list):
            for item in node:
                yield from cases(item)

    case = next(cases(saved))
    assert case["expected"].endswith("T[a:text,Element:Text:text]{('1', null) ; (null, '')})}")
    path = tmp_path / "a.xml"
    path.write_text(case["xml"], "utf-8")
    got = parse_file(path)
    assert got.headers == ["a", "Element:Text"]
    assert [[row[n] for n in got.headers] for row in got.rows] == [["1", None], [None, ""]]
