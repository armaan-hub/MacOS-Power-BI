"""UX26.B1: XML records that leave a field out or add one. Power BI: tests/pq_xml_tables_answers.json a01."""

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
