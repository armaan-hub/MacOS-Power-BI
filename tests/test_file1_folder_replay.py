"""FILE1 pass 3: the saved Folder.Files / Folder.Contents answers over the synthetic probe trees.

tests/pq_file1_trees.json holds the file names, sizes and bytes (bytes only below 4 KB) of the probe trees f1, f1c, f1k,
f1m and f1p, with each folder's listing in the order Power BI returned (the Folder.Contents dumps). The engine reads
them through a provider; the file system order is never used. The three date columns are compared by kind only
(the dates are file-system values). Rows that cannot be reproduced are in SKIPPED with the reason.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import re
from pathlib import Path

import pytest

from analytics_studio.m_engine import files as F
from analytics_studio.m_engine.evaluator import evaluate_to_text

HERE = Path(__file__).resolve().parent
TREES = json.loads((HERE / "pq_file1_trees.json").read_text(encoding="utf-8"))
ROWS = json.loads((HERE / "pq_file1_folder_answers.json").read_text(encoding="utf-8"))
TICK = int((dt.datetime(2026, 1, 1) - dt.datetime(1, 1, 1)).total_seconds() * 10_000_000)
DATE = re.compile(r"datetime:[0-9T:.\-]+")

LAZY = "Power BI returns a lazy table: the missing-folder error is raised when rows are read; the engine raises at the call"
SKIPPED_BY_ID = {
    "e_nonexist_cols@answers_f1e.json": LAZY + " (the column names are asked)",
    "e_nonexist_cols": LAZY + " (the column names are asked)",
}


def skip_reason(row: dict):
    """The reason a saved row is not replayed, or None."""
    if row["id"] in SKIPPED_BY_ID:
        return SKIPPED_BY_ID[row["id"]]
    if "f1big" in row["m"]:
        return "the 2,000-file tree f1big: per-file sizes are not recorded and the order is only partly recorded"
    if row["answer"].startswith("ERR:PARTITION"):
        return "a named option: the Power BI answer is a host PARTITION error the engine cannot reproduce"
    if row["answer"] == "UNREPRESENTABLE" and "Folder." in row["m"]:
        return LAZY + " (the answer is a table that cannot be printed)"
    return None


TREE_KEYS = {name.lower(): name for name in TREES}


def _split(path: str):
    """(tree, relative folder with '/', or None outside the fixture mount)."""
    text = path.replace("/", "\\")
    low = text.lower()
    at = low.find("\\fixtures\\")
    if at < 0:
        return None
    parts = [p for p in text[at + len("\\fixtures\\"):].split("\\") if p]
    if not parts:
        return None
    return parts[0], "/".join(parts[1:])


class TreeProvider(F.FileProvider):
    def _entry(self, path: str):
        split = _split(path)
        if split is None or split[0].lower() not in TREE_KEYS:
            return None, None
        tree, rel = TREE_KEYS[split[0].lower()], split[1]
        if rel == "":
            return tree, None
        parent, _, base = rel.rpartition("/")
        for entry in TREES[tree]["dirs"].get(parent, []):
            if entry[0] == base:
                return tree, entry
        return tree, None

    def kind(self, path: str):
        tree, entry = self._entry(path)
        if tree is None:
            return None
        rel = _split(path)[1]
        if entry is None:
            return "dir" if rel == "" or rel in TREES[tree]["dirs"] else None
        return "dir" if entry[1] else "file"

    def read_file(self, path: str) -> bytes:
        _, entry = self._entry(path)
        if entry is None or entry[1]:
            raise FileNotFoundError(path)
        data = base64.b64decode(entry[3]) if entry[3] else b""
        return data + b"x" * (entry[2] - len(data))  # the stored head, padded to the recorded size

    def list_dir(self, path: str) -> list:
        tree, rel = _split(path)
        tree = TREE_KEYS[tree.lower()]
        out = []
        for name, is_dir, size, _ in TREES[tree]["dirs"].get(rel, []):
            out.append(dict(name=name, is_dir=bool(is_dir), size=size, hidden=name.startswith("."),
                            readonly=False, mtime=TICK, btime=TICK, atime=TICK))
        return out


def _normalize(text: str) -> str:
    return DATE.sub("datetime:<d>", text)


@pytest.fixture(autouse=True)
def _provider():
    with F.use_provider(TreeProvider()):
        yield


@pytest.mark.parametrize("row", [r for r in ROWS if skip_reason(r) is None], ids=lambda r: r["id"])
def test_saved_folder_answer(row: dict) -> None:
    got = evaluate_to_text(row["m"])
    assert _normalize(got) == _normalize(row["answer"])


def test_every_skipped_row_has_a_reason() -> None:
    skipped = [(r["id"], skip_reason(r)) for r in ROWS if skip_reason(r) is not None]
    assert skipped and all(reason for _, reason in skipped)
