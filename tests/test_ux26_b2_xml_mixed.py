"""UX26.B2 OI-683: XML mixed content inside a record loads and drops the text (saved answer a02_mixed_content_T)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from analytics_studio.file_import import FileImportError, parse_file

ANSWERS = json.loads((Path(__file__).parent / "pq_xml_tables_answers.json").read_text())


def test_the_text_beside_child_elements_is_dropped(tmp_path) -> None:
    items = ANSWERS if isinstance(ANSWERS, list) else next(v for v in ANSWERS.values() if isinstance(v, list))
    case = next(item for item in items if item["id"] == "a02_mixed_content_T")
    assert "T[b:text]{('1') ; ('2')}" in case["expected"]
    path = tmp_path / "m.xml"
    path.write_text(case["xml"])
    candidate = parse_file(path, {})
    assert candidate.headers == ["b"]
    assert [row["b"] for row in candidate.rows] == ["1", "2"]


def test_a_record_that_is_only_text_is_still_refused(tmp_path) -> None:
    path = tmp_path / "t.xml"
    path.write_text("<r><i>abc</i><i>def</i></r>")  # UX27.B1 OI-708: one such record now loads (r527_T)
    with pytest.raises(FileImportError, match="mixed content"):
        parse_file(path, {})
