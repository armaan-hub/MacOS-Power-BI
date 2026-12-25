"""UX18.4: no fixture relies on an absolute path (OI-357)."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"

# Saved projects that name the temp file they were written from.  Each one is opened only through a copy whose path
# points into the test's tmp_path, by the test file named here.  A new fixture must not be added to this list:
# write it with a test that does the same, or without a path.
OVERWRITTEN_BY_THEIR_TEST = {
    "ux133_two_measures_project.npa": "tests/test_ux13_visuals.py",
    "ux143_panes_project.npa": "tests/test_ux14_panes.py",
    "ux73_old_project.npa": "tests/test_ux7_clean.py",
    "ux75_old_project.npa": "tests/test_ux7_report_format.py",
}
# a whole JSON string that is an absolute path, or a file path written inside Power Query M
ABSOLUTE = re.compile(r'^(?:/(?:private|Users|tmp|var|home|Volumes)/|[A-Za-z]:\\)|File\.Contents\("(?:/|[A-Za-z]:)')


def _strings(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def _fixtures_with_absolute_paths(folder: Path) -> set[str]:
    found = set()
    for path in sorted(folder.rglob("*")):
        if not path.is_file():
            continue
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
        if path.suffix != ".json" and any(ABSOLUTE.search(text) for text in _strings(document)):
            found.add(path.relative_to(folder).as_posix())
    return found


def test_no_fixture_holds_an_absolute_path_the_app_would_open():
    assert _fixtures_with_absolute_paths(FIXTURES) == set(OVERWRITTEN_BY_THEIR_TEST)
    for fixture, test_file in OVERWRITTEN_BY_THEIR_TEST.items():
        assert fixture in (ROOT / test_file).read_text(encoding="utf-8"), f"{test_file} no longer uses {fixture}"


def test_the_path_check_sees_a_planted_fixture(tmp_path):
    (tmp_path / "new.npa").write_text(json.dumps({"data_sources": [{"path": "/private/tmp/gone/a.csv"}]}), "utf-8")
    (tmp_path / "query.npa").write_text(json.dumps({"m": 'File.Contents("/Users/x/a.csv")'}), "utf-8")
    (tmp_path / "clean.npa").write_text(json.dumps({"data_sources": [{"path": "a.csv"}]}), "utf-8")
    assert _fixtures_with_absolute_paths(tmp_path) == {"new.npa", "query.npa"}
