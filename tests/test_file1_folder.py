"""FILE1 pass 2: Folder.Files, Folder.Contents and File.Contents over a temporary folder tree.

The tree is built in a temporary directory; a provider maps the script path \\Fixtures (any case) to that directory.
Expected values are the measured Power BI rules (corpus2/file1/model.py and answers): order = provider order, the
Extension, Folder Path, Content Type, Kind and error texts. Dates come from the file system and are only type-checked.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from analytics_studio.m_engine import files as F
from analytics_studio.m_engine import folder_fns as FF
from analytics_studio.m_engine.evaluator import evaluate_to_text

MOUNT = "\\\\Fixtures\\share"


class DiskProvider(F.FileProvider):
    """Maps MOUNT (any case) to a real directory; hidden = a leading dot in the name (test choice)."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def _local(self, path: str) -> Path | None:
        text = path.replace("/", "\\")
        if not text.lower().startswith(MOUNT.lower()):
            return None
        rest = text[len(MOUNT):].strip("\\")
        return self.root.joinpath(*[part for part in rest.split("\\") if part])

    def kind(self, path: str):
        local = self._local(path)
        if local is None:
            return None
        if local.is_dir():
            return "dir"
        return "file" if local.is_file() else None

    def read_file(self, path: str) -> bytes:
        return self._local(path).read_bytes()

    def list_dir(self, path: str) -> list:
        out = []
        for de in os.scandir(self._local(path)):
            st = de.stat(follow_symlinks=False)
            out.append(dict(name=de.name, is_dir=de.is_dir(follow_symlinks=False), size=st.st_size,
                            hidden=de.name.startswith("."), readonly=False,
                            mtime=int(st.st_mtime * 10**7) + 621355968000000000,
                            btime=int(st.st_mtime * 10**7) + 621355968000000000,
                            atime=int(st.st_atime * 10**7) + 621355968000000000))
        return out


def _make_tree(root: Path) -> None:
    (root / "with space.csv").write_bytes(b"a,b\n1,2\n")
    (root / "a.b.csv").write_bytes(b"x\n")
    (root / "Jun.CSV").write_bytes(b"c\n")
    (root / "noext").write_bytes(b"plain")
    (root / ".hidden").write_bytes(b"h")
    (root / "empty.csv").write_bytes(b"")
    (root / "data.csv.d").mkdir()
    (root / "data.csv.d" / "in.txt").write_bytes(b"in")
    (root / "sub").mkdir()
    (root / "sub" / "s.txt").write_bytes(b"s")
    (root / "sub" / "nested").mkdir()
    (root / "sub" / "nested" / "n.csv").write_bytes(b"n\n")


@pytest.fixture
def tree(tmp_path, monkeypatch):
    root = tmp_path / "tree"
    root.mkdir()
    _make_tree(root)
    with F.use_provider(DiskProvider(root)):
        yield root


def _t(text: str) -> str:
    """The canonical text of an M text value: backslashes doubled."""
    return 'text:"' + text.replace("\\", "\\\\") + '"'


def _run(expr: str) -> str:
    return evaluate_to_text(expr)


def test_folder_files_is_own_files_then_subfolders_in_provider_order(tree) -> None:
    provider = DiskProvider(tree)
    root_names = [e["name"] for e in provider.list_dir(MOUNT + "\\")]
    expected_files = [n for n in root_names if (tree / n).is_file()]
    names = _run(f'List.Transform(Table.ToRows(Table.SelectColumns(Folder.Files("{MOUNT}"),{{"Name"}})), each _{{0}})')
    for name in expected_files:
        assert f'text:"{name}"' in names
    # subfolder files come after the root files, depth first (sub/s.txt, sub/nested/n.csv; data.csv.d/in.txt)
    assert names.index('text:"n.csv"') > names.index(f'text:"{expected_files[-1]}"')


def test_folder_files_count_and_columns(tree) -> None:
    assert _run(f'Table.RowCount(Folder.Files("{MOUNT}"))') == "V:number:9"
    cols = _run(f'Table.ColumnNames(Folder.Files("{MOUNT}"))')
    assert cols == 'V:list:[text:"Content",text:"Name",text:"Extension",text:"Date accessed",text:"Date modified",text:"Date created",text:"Attributes",text:"Folder Path"]'


def test_extension_is_dot_rule_and_folder_path_text(tree) -> None:
    text = _run(f'List.Transform(Table.ToRows(Table.SelectColumns(Folder.Files("{MOUNT}"),{{"Name","Extension","Folder Path"}})), each _{{0}} & "|" & _{{1}} & "|" & _{{2}})')
    assert _t("with space.csv|.csv|\\\\fixtures\\share\\") in text
    assert 'text:"a.b.csv|.csv|' in text
    assert 'text:"Jun.CSV|.CSV|' in text
    assert 'text:"noext||' in text
    assert 'text:".hidden|.hidden|' in text
    assert _t("s.txt|.txt|\\\\fixtures\\share\\sub\\") in text
    assert _t("n.csv|.csv|\\\\fixtures\\share\\sub\\nested\\") in text


def test_folder_path_forward_slash_and_trailing_backslash_give_same_rows(tree) -> None:
    a = _run(f'Table.RowCount(Folder.Files("{MOUNT}\\\\"))')
    b = _run(f'Table.RowCount(Folder.Files("{MOUNT}"))')
    c = _run('Table.RowCount(Folder.Files("//Fixtures/share/sub"))')
    assert a == b == "V:number:9" and c == "V:number:2"


def test_attributes_content_type_and_kind(tree) -> None:
    text = _run(f'let R = Table.SelectRows(Folder.Files("{MOUNT}"), each [Name] = "with space.csv") in Table.ToRows(Table.SelectColumns(R,{{"Attributes"}})){{0}}{{0}}[Kind] & "|" & Record.Field(Table.ToRows(Table.SelectColumns(R,{{"Attributes"}})){{0}}{{0}}, "Content Type")')
    assert text == 'V:text:"CSV File|text/csv"'
    noext = _run(f'let R = Table.SelectRows(Folder.Files("{MOUNT}"), each [Name] = "noext") in Record.Field(Table.ToRows(Table.SelectColumns(R,{{"Attributes"}})){{0}}{{0}}, "Kind")')
    assert noext == 'V:text:"Text File"'  # the content sniff: bytes without NUL are text


def test_folder_contents_one_level_with_nested_folder_table(tree) -> None:
    rows = _run(f'List.Transform(Table.ToRows(Table.SelectColumns(Folder.Contents("{MOUNT}"),{{"Name","Extension"}})), each _{{0}} & "|" & _{{1}})')
    assert 'text:"data.csv.d|"' in rows
    assert 'text:"sub|"' in rows
    assert 'text:"s.txt' not in rows  # one level only
    nested = _run(f'Table.RowCount(Table.SelectRows(Folder.Contents("{MOUNT}"), each [Name] = "data.csv.d"){{0}}[Content])')
    assert nested == "V:number:1"


def test_missing_folder_text(tree) -> None:
    assert _run(f'Folder.Files("{MOUNT}\\nope")') == "ERR:DataSource.NotFound: File or Folder: We couldn't find the folder '\\\\fixtures\\share\\nope\\*'."


def test_file_as_folder_is_io_error_267(tree) -> None:
    assert _run(f'Folder.Files("{MOUNT}\\with space.csv")') == "ERR:DataSource.Error: We got the IO error '267' while trying to access the path '\\\\fixtures\\share\\with space.csv\\*'."


def test_folder_argument_errors(tree) -> None:
    assert _run('Folder.Files("sub")') == "ERR:DataFormat.Error: The supplied folder path must be a valid absolute path."
    assert _run('Folder.Files("")') == "ERR:Expression.Error: The path is not of a legal form."
    assert _run("Folder.Files(null)") == "ERR:Expression.Error: We cannot convert the value null to type Text."
    assert _run("Folder.Files(5)") == "ERR:Expression.Error: We cannot convert the value 5 to type Text."
    assert _run('Folder.Files("\\\\")') == "ERR:DataFormat.Error: The supplied folder path must be a valid absolute path."


def test_named_folder_option_is_refused_and_empty_record_accepted(tree) -> None:
    assert _run(f'Table.RowCount(Folder.Files("{MOUNT}", []))') == "V:number:9"
    assert _run(f'Folder.Files("{MOUNT}", [Recursive=false])') == "ERR:DataSource.Error: Folder.Files: This function doesn't support the query option 'Recursive' with value 'false'."


def test_no_provider_is_an_explicit_engine_gap() -> None:
    assert "not supported by this engine yet" in _run('Folder.Files("\\\\Fixtures\\\\share")')
    assert "not supported by this engine yet" in _run('File.Contents("\\\\Fixtures\\a.csv")')


def test_file_contents_meta_and_options(tree) -> None:
    assert _run(f'Binary.Length(File.Contents("{MOUNT}\\with space.csv", []))') == "V:number:8"
    assert _run(f'Binary.Length(File.Contents("{MOUNT}\\with space.csv", [IsResource=true]))') == \
        "ERR:DataSource.Error: File.Contents: This function doesn't support the query option 'IsResource' with value 'true'."
    meta = _run(f'Value.Metadata(File.Contents("{MOUNT}\\with space.csv"))')
    assert meta.startswith('V:record:["Content.Type"=text:"text/csv"')


def test_nested_folder_and_helpers_are_pure() -> None:
    assert FF.folder_path_text("\\\\MAC\\Home\\x\\.\\y\\..\\z") == "\\\\mac\\Home\\x\\z\\"
    assert FF.extension("a.b.csv", False) == ".csv"
    assert FF.extension("data.csv.d", True) == ""
    assert FF.sniff(b"PK\x03\x04rest") == "application/x-zip-compressed"
    assert FF.kind_text("text/csv", False) == "CSV File"


# ---- the app path: a query reads a chosen folder (m_query_source) -----------------------------------------------------

from analytics_studio import m_query_source as Q  # noqa: E402
from analytics_studio.transformations import TransformationError  # noqa: E402

COMBINE = r'''let
  Source = Folder.Files("\\Fixtures\share"),
  CsvOnly = Table.SelectRows(Source, each Text.Lower([Extension]) = ".csv"),
  Parsed = Table.AddColumn(CsvOnly, "Data", each Table.PromoteHeaders(Csv.Document([Content], [Delimiter=",", Encoding=65001, QuoteStyle=QuoteStyle.Csv]))),
  Combined = Table.Combine(Parsed[Data])
in Combined'''


def test_combine_files_query_reads_the_chosen_folder(tmp_path) -> None:
    root = tmp_path / "chosen"
    root.mkdir()
    _make_tree(root)
    candidate = Q.evaluate_m_query(COMBINE, "src", "Q", files={"\\\\Fixtures\\share": str(root)})
    assert candidate.headers == ["a", "b", "c", "x", "n"]
    assert len(candidate.rows) == 1
    assert candidate.rows[0]["a"] == "1" and candidate.rows[0]["b"] == "2"
    assert candidate.rows[0]["c"] is None and candidate.rows[0]["n"] is None


def test_folder_read_without_a_choice_asks_for_a_folder() -> None:
    with pytest.raises(TransformationError) as caught:
        Q.evaluate_m_query(COMBINE, "src", "Q", files={})
    assert isinstance(caught.value, Q.FileChoiceNeeded) and caught.value.folder is True
    assert "Choose that folder on this Mac." in str(caught.value)


def test_chosen_folder_provider_refuses_other_paths(tmp_path) -> None:
    root = tmp_path / "chosen"
    root.mkdir()
    _make_tree(root)
    provider = Q._ChosenFoldersProvider([("\\\\Fixtures\\share", str(root))])
    assert provider.kind("\\\\Fixtures\\share") == "dir"
    assert provider.kind("\\\\Fixtures\\share\\sub") == "dir"
    assert provider.kind("\\\\Fixtures\\share\\..\\..\\etc") is None
    assert provider.kind("\\\\Fixtures\\other") is None


def test_total_bytes_limit_applies_to_folder_reads(tmp_path, monkeypatch) -> None:
    root = tmp_path / "chosen"
    root.mkdir()
    _make_tree(root)
    monkeypatch.setattr(Q, "MAX_SOURCE_BYTES", 4)
    with pytest.raises(TransformationError) as caught:
        Q.evaluate_m_query(COMBINE, "src", "Q", files={"\\\\Fixtures\\share": str(root)})
    assert "larger than the" in str(caught.value)


def test_read_query_file_accepts_a_folder_and_refuses_a_file(tmp_path) -> None:
    root = tmp_path / "chosen"
    root.mkdir()
    (root / "a.csv").write_bytes(b"a\n")
    assert Q.read_query_file(str(root), Q.KIND_FOLDER) == str(root.resolve()).encode()
    with pytest.raises(TransformationError):
        Q.read_query_file(str(root / "a.csv"), Q.KIND_FOLDER)


def test_excel_helpers() -> None:
    assert _run("Table.ColumnNames(Excel.CurrentWorkbook())") == 'V:list:[text:"Content",text:"Name"]'
    assert _run("Table.RowCount(Excel.CurrentWorkbook())") == "V:number:0"
    assert _run("Table.RowCount(Excel.ShapeTable(#table({\"a\"},{{1},{2}})))") == "V:number:2"
    assert "not supported by this engine yet" in _run('Excel.ShapeTable(#table({"a"},{{1}}), [Foo=1])')
    assert "not supported by this engine yet" in _run("Tables.GetRelationships(#table({\"a\"},{{1}}))")
