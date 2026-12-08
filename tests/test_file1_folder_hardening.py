"""FILE1 pass 4 (hardening): links, special files, byte limit, local dates, folder-and-file conflict, longest key.

Everything runs over temporary folders. The chosen-folder provider is the real one from m_query_source; the script
path is a fixed Windows-style text that the provider maps to the temporary folder. Nothing outside a test's own
temporary folder is read, and the outside file in the link test holds a marker that must never reach a result.
"""

from __future__ import annotations

import os
import stat
from types import SimpleNamespace

import pytest

from analytics_studio import m_query_source as Q
from analytics_studio.m_engine import clock as C
from analytics_studio.m_engine import files as F
from analytics_studio.m_engine import folder_fns as FF
from analytics_studio.m_engine.evaluator import evaluate_to_text
from analytics_studio.transformations import TransformationError

SCRIPT = "\\\\Fixtures\\share\\data"
MARKER = b"OUTSIDE-MARKER-7f3a"
MIB = 1024 * 1024


def _provider(root) -> Q._ChosenFoldersProvider:
    return Q._ChosenFoldersProvider([(SCRIPT, str(root))])


def _folder_expr(name_filter: str = "") -> str:
    base = f'Folder.Contents("{SCRIPT}")'
    return f'Table.SelectRows({base}, each [Name] = "{name_filter}"){{0}}[Content]' if name_filter else base


@pytest.fixture
def special_tree(tmp_path):
    """A chosen folder with an ordinary file, a link to a file outside it, a link to /dev/null, and a fifo."""
    root = tmp_path / "chosen"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_bytes(MARKER)
    (root / "ok.csv").write_bytes(b"a,b\n1,2\n")
    os.symlink(outside, root / "link.txt")
    os.symlink("/dev/null", root / "devnull")
    os.mkfifo(root / "pipe")
    return root


def test_listing_keeps_special_entries_and_reads_nothing_outside(special_tree):
    provider = _provider(special_tree)
    with F.use_provider(provider):
        listed = {e["name"]: e for e in provider.list_dir(SCRIPT)}
        assert set(listed) == {"ok.csv", "link.txt", "devnull", "pipe"}
        assert listed["link.txt"]["is_dir"] is False  # the link is listed as itself, not followed
        out = evaluate_to_text(
            f'Table.RowCount(Folder.Contents("{SCRIPT}"))'
        )
        assert out == "V:number:4"
        # a row of a special entry is listed; its Content is refused and the refusal names the file
        content = evaluate_to_text(
            'Table.SelectRows(Folder.Contents("' + SCRIPT + '"), each [Name] = "link.txt"){0}[Content]'
        )
        assert content.startswith("ERR:DataSource.NotFound:") and "Could not find file" in content
        assert "MARKER" not in content and "OUTSIDE" not in content


def test_refused_special_entries_have_empty_content_type_and_file_kind(special_tree):
    # a name outside the extension table is sniffed from its head; a refused head gives ""
    os.symlink(special_tree.parent / "outside.txt", special_tree / "link.dat")
    provider = _provider(special_tree)
    for name in ("link.dat", "devnull", "pipe"):
        entry = {"name": name, "is_dir": False}
        assert FF._content_type(provider, f"{SCRIPT}\\{name}", entry) == ""
        assert FF.kind_text("", False) == "File"
    # a link whose name is in the extension table keeps the table's type; its Content still refuses
    assert FF._content_type(provider, f"{SCRIPT}\\link.txt", {"name": "link.txt", "is_dir": False}) == "text/plain"


def test_link_out_and_device_and_fifo_are_refused_at_read(special_tree):
    provider = _provider(special_tree)
    for name in ("link.txt", "devnull", "pipe"):
        with pytest.raises(Exception) as info:
            provider.read_file(f"{SCRIPT}\\{name}")
        assert "Could not find file" in str(info.value)
        with pytest.raises(Exception):
            provider.read_head(f"{SCRIPT}\\{name}", 256)  # a refused head is b"" in folder_fns, never a read


def test_link_inside_folder_is_followed_inside_only(special_tree):
    inside = special_tree / "real.csv"
    inside.write_bytes(b"x\n1\n")
    os.symlink(inside, special_tree / "alias.csv")
    provider = _provider(special_tree)
    assert provider.read_file(f"{SCRIPT}\\alias.csv") == b"x\n1\n"


def test_sniff_reads_only_the_head_and_is_not_counted(tmp_path, monkeypatch):
    root = tmp_path / "chosen"
    root.mkdir()
    for i in range(6):
        (root / f"f{i}.dat").write_bytes(b"\x00" * (3 * MIB))
    monkeypatch.setattr(Q, "MAX_SOURCE_BYTES", 10 * MIB)
    provider = _provider(root)
    with F.use_provider(provider):
        # listing Name only, sniffing every head: nothing counted
        out = evaluate_to_text(
            'Table.SelectColumns(Folder.Contents("' + SCRIPT + '"), {"Name"})'
        )
        assert "ERR" not in out
        # reading the same file twice counts it once
        provider.read_file(f"{SCRIPT}\\f0.dat")
        provider.read_file(f"{SCRIPT}\\f0.dat")
        assert provider._total == 3 * MIB
        # the fourth distinct file takes the total past 10 MiB
        for i in (1, 2):
            provider.read_file(f"{SCRIPT}\\f{i}.dat")
        with pytest.raises(Exception) as info:
            provider.read_file(f"{SCRIPT}\\f3.dat")
        assert "import limit" in str(info.value)


def test_reading_all_contents_hits_the_limit(tmp_path, monkeypatch):
    root = tmp_path / "chosen"
    root.mkdir()
    for i in range(6):
        (root / f"f{i}.dat").write_bytes(b"\x00" * (3 * MIB))
    monkeypatch.setattr(Q, "MAX_SOURCE_BYTES", 10 * MIB)
    provider = _provider(root)
    with F.use_provider(provider):
        with pytest.raises(Exception) as info:
            for i in range(6):
                provider.read_file(f"{SCRIPT}\\f{i}.dat")
        assert "import limit" in str(info.value)


def test_dates_are_local_naive_with_frozen_zone(tmp_path):
    root = tmp_path / "chosen"
    root.mkdir()
    path = root / "d.txt"
    path.write_bytes(b"x")
    os.utime(path, (1_700_000_000, 1_700_000_100))  # atime, mtime
    provider = _provider(root)
    offset = 240  # +04:00
    with C.freeze(621_355_968_000_000_000, offset):
        entry = next(e for e in provider.list_dir(SCRIPT) if e["name"] == "d.txt")
        utc_mtime = 1_700_000_100 * 10**7 + 621_355_968_000_000_000
        assert entry["mtime"] == utc_mtime + offset * 600_000_000
        st = os.stat(path, follow_symlinks=False)
        birth = getattr(st, "st_birthtime", None)
        if birth is None:
            birth = min(st.st_mtime, st.st_ctime)
        assert entry["btime"] == int(birth * 10**7) + 621_355_968_000_000_000 + offset * 600_000_000


def test_birth_time_falls_back_to_earliest_of_mtime_and_ctime(tmp_path, monkeypatch):
    root = tmp_path / "chosen"
    root.mkdir()
    fake = SimpleNamespace(st_size=1, st_mode=stat.S_IFREG | 0o644, st_mtime=1_700_000_500.0,
                           st_ctime=1_700_000_200.0, st_atime=1_700_000_000.0)

    class Entry:
        name = "f.txt"

        def is_dir(self, follow_symlinks=True):
            return False

        def stat(self, follow_symlinks=True):
            return fake

    monkeypatch.setattr(Q.os, "scandir", lambda _path: [Entry()])
    provider = _provider(root)
    with C.freeze(621_355_968_000_000_000, 0):
        entry = provider.list_dir(SCRIPT)[0]
    assert entry["btime"] == int(1_700_000_200.0 * 10**7) + 621_355_968_000_000_000


def test_same_path_as_folder_and_file_is_refused(tmp_path):
    root = tmp_path / "chosen"
    root.mkdir()
    (root / "x.csv").write_bytes(b"a\n1\n")
    script = (
        'let A = Folder.Files("' + SCRIPT + '"), '
        'B = Csv.Document(File.Contents("' + SCRIPT + '"), [Delimiter=",", Encoding=65001]) in B'
    )
    with pytest.raises(TransformationError) as info:
        Q.evaluate_m_query(script, "src", "Q", files={"\\\\Fixtures\\share": str(root)})
    assert "This path is used as a folder and as a file." in str(info.value)


def test_longest_matching_key_wins(tmp_path):
    outer = tmp_path / "outer"
    inner = tmp_path / "inner"
    outer.mkdir()
    inner.mkdir()
    (outer / "x.txt").write_bytes(b"OUTER")
    (inner / "x.txt").write_bytes(b"INNER")
    provider = Q._ChosenFoldersProvider([
        ("\\\\Fixtures\\share", str(outer)),
        ("\\\\Fixtures\\share\\data", str(inner)),
    ])
    assert provider.read_file("\\\\Fixtures\\share\\data\\x.txt") == b"INNER"
    (outer / "other").mkdir()
    (outer / "other" / "y.txt").write_bytes(b"OTHER")
    assert provider.read_file("\\\\Fixtures\\share\\other\\y.txt") == b"OTHER"
