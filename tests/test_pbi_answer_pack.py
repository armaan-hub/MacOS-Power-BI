"""UX9.7: the Power BI answer check pack covers every parked row, builds the same bytes twice and talks to nothing."""
from __future__ import annotations

import ast
import csv
import io
import json
import re
from pathlib import Path

import openpyxl

from tools import pbi_answer_pack as pack

TEXT = pack.OPEN_ITEMS.read_text(encoding="utf-8")


def _files(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.iterdir()}


def test_check_passes_on_the_current_open_items() -> None:
    assert pack.main(["--check"]) == 0


def test_every_parked_row_of_open_items_is_covered() -> None:
    parked = [line.split("|")[1].strip() for line in TEXT.splitlines()
              if line.startswith("|") and line.rstrip().rstrip("|").rsplit("|", 1)[-1].strip().startswith("NEEDS-PBI-CHECK")]
    assert parked
    assert set(parked) <= {item["row"] for item in pack.items(pack.rows(TEXT))}


def test_a_new_row_without_an_entry_fails_the_check() -> None:
    new = TEXT + "\n| OI-999 | chart | a new question | source | NEEDS-PBI-CHECK |\n"
    assert pack.missing(pack.rows(new)) == ["OI-999"]


def test_numbered_sub_questions_are_separate_items() -> None:
    ids = [item["id"] for item in pack.items(pack.rows(TEXT))]
    assert len(ids) == len(set(ids))
    assert {"OI-105_1", "OI-105_4", "OI-107_5", "OI-111_4"} <= set(ids)


def test_every_item_has_data_steps_and_an_answer_file(tmp_path: Path) -> None:
    listed = pack.build(tmp_path, TEXT)
    for item in listed:
        assert item["steps"] and item["capture"] and item["changes"] and item["question"], item["id"]
        assert item["data"] and all((tmp_path / name).stat().st_size for name in item["data"]), item["id"]
        assert item["answer_file"] == f"tests/pbi_answers_ux9_{item['id']}.json"
        assert item["kind"] in (pack.DAX, pack.M, pack.UI)
        if item["kind"] == pack.DAX:
            expressions = json.loads((tmp_path / item["dax_file"]).read_text())
            assert expressions and all(isinstance(e, str) for e in expressions)
        if item["kind"] == pack.M:
            assert pack.PACK in (tmp_path / item["query_file"]).read_text()


def test_build_is_deterministic(tmp_path: Path) -> None:
    pack.build(tmp_path / "a", TEXT)
    pack.build(tmp_path / "b", TEXT)
    assert _files(tmp_path / "a") == _files(tmp_path / "b")


def test_the_workbooks_open_with_the_intended_cells(tmp_path: Path) -> None:
    pack.build(tmp_path, TEXT)
    iso = openpyxl.load_workbook(tmp_path / "iso_text.xlsx")["Data"]
    assert iso["B2"].value == "2024-01-01" and iso["B2"].data_type != "d"
    blanks = openpyxl.load_workbook(tmp_path / "blanks.xlsx")["Data"]
    assert [c.value for c in blanks[3]] == [2, None, None]


def test_the_script_imports_nothing_that_talks_to_power_bi() -> None:
    names = []
    for node in ast.walk(ast.parse(Path(pack.__file__).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names += [node.module or ""] + [a.name for a in node.names]
    banned = ("oracle", "pbi_probe", "pbi_freeze", "pbi_model", "subprocess", "socket")
    assert not [n for n in names if any(b in n for b in banned)]


def test_nothing_is_written_inside_the_repository() -> None:
    target = pack.ROOT / "pbi_pack_must_not_exist"
    try:
        pack.build(target, TEXT)
    except ValueError:
        pass
    else:
        raise AssertionError("a build inside the repository was accepted")
    assert not target.exists()


def test_the_colour_scale_data_can_tell_the_scaling_rules_apart() -> None:
    assert pack.ITEMS["OI-006"]["data"] == ["scales.csv"]
    cells = list(csv.DictReader(io.StringIO(pack.DATA["scales.csv"]().decode())))
    columns = {name: [int(c["Amount"]) for c in cells if c["Channel"] == name] for name in ("Online", "Store")}
    online, store = columns["Online"], columns["Store"]
    assert min(online) != min(store) and max(online) != max(store)
    assert set(online) & set(store) and all(len(set(v)) < len(v) for v in columns.values())
    assert len({(c["Item"], c["Channel"]) for c in cells}) == len(cells)
    assert max(online.index(min(online)), store.index(max(store))) >= 50  # an extreme past the 50-row cut


def test_steps_name_only_query_files_that_are_built(tmp_path: Path) -> None:
    for item in pack.build(tmp_path, TEXT):
        named = set(re.findall(r"query[\w-]*\.m\b", " ".join(item["steps"])))
        assert named == ({item["query_file"]} if item["kind"] == pack.M else set()), item["id"]
