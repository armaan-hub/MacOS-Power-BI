"""UX21.B2 OI-374, OI-375: date text read as the saved Power BI answers (tests/pq_convert_answers.json) say."""

import json
from pathlib import Path

import pytest

from analytics_studio import file_import as F
from analytics_studio.power_query_values import cell_to_text, is_cell_error
from analytics_studio.transformations import apply_transformations
from tests.test_ux19_b4_rest import _new_import_options

ANSWERS = json.loads(Path(__file__).with_name("pq_convert_answers.json").read_text(encoding="utf-8"))
SAVED = {(a["target"], a["text"]): a for a in ANSWERS}


def _convert(tmp_path, text, target, options=None):
    path = tmp_path / "d.csv"
    path.write_text(f'd,n\n"{text}",1\n')
    loaded = F.parse_file(path, options=options or _new_import_options(path), import_rules=2)
    value = apply_transformations(loaded, [{"op": "convert_type", "column": "d", "type": target}]).rows[0]["d"]
    return "error" if is_cell_error(value) else cell_to_text(value)


def _power_bi(target, text):
    answer = SAVED[(target, text)]
    return "error" if answer["power_bi"] == "error" else answer["value"]


@pytest.mark.parametrize("target", ["date", "datetime"])
def test_oi374_month_dot_four_digit_year(tmp_path, target):
    assert _convert(tmp_path, "1.4999", target) == _power_bi(target, "1.4999")
