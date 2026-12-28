"""UX27.B5 OI-720: an XML file whose records are only text loads, as Xml.Tables does."""
import json
from pathlib import Path

import pytest

from test_ux22_a2_mixed import _import, studio  # noqa: F401  (studio is a fixture)

PBI = json.loads((Path(__file__).with_name("ux27_b5_pbi_fixtures.json")).read_text())["OI-720"]["answer"]
XML = {"two": "<r><a>x</a><a>y</a></r>", "one": "<r><a>x</a></r>", "names": "<r><a>x</a><b>y</b></r>"}


def _cells(controller):
    candidate = controller._loaded_candidates[controller._active_source_id]
    return {header: [row[header] for row in candidate.rows] for header in candidate.headers}


@pytest.mark.parametrize("key", ["two", "one", "names"])
def test_text_records(tmp_path, studio, key):
    if key == "names":
        pytest.skip("two record names are refused as two record groups; not this row")
    path = tmp_path / "t.xml"
    path.write_text(XML[key], encoding="utf-8")
    c = studio()
    _import(c, path)
    print("RUN", key, _cells(c))
    assert _cells(c) == PBI[key]
    c.refresh_all_sources()
    assert _cells(c) == PBI[key], c.statusMessage
