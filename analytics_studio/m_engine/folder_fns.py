"""FILE1 pass 2: File.Contents, Folder.Files and Folder.Contents through the engine's file provider (files.py).

Rules are measured on Power BI (corpus2/file1/answers*.json); the content-type table and the Folder Path, Extension and
Attributes rules are ported from corpus2/file1/model.py. Dates, Hidden and the enumeration order come from the provider.
Named options are refused (the measured Power BI answer for them is a host error that the engine cannot reproduce).
"""

from __future__ import annotations

import re

from . import files as F
from . import values as V
from .values import MError

ATTR_FIELDS = ["Content Type", "Kind", "Size", "ReadOnly", "Hidden", "System", "Directory", "Archive",
               "Device", "Normal", "Temporary", "SparseFile", "ReparsePoint", "Compressed", "Offline",
               "NotContentIndexed", "Encrypted", "ChangeTime", "SymbolicLink", "MountPoint"]
FOLDER_COLUMNS = ("Content", "Name", "Extension", "Date accessed", "Date modified", "Date created", "Attributes",
                  "Folder Path")
EXT_MIME = {
    ".csv": "text/csv", ".txt": "text/plain", ".json": "application/json", ".xml": "text/xml",
    ".html": "text/html", ".htm": "text/html", ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12", ".xlsb": "application/vnd.ms-excel.sheet.binary.macroEnabled.12",
    ".xls": "application/vnd.ms-excel", ".zip": "application/x-zip-compressed", ".gz": "application/x-gzip",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".exe": "application/x-msdownload",
    ".parquet": "application/x-parquet",
}
_ABSOLUTE = re.compile(r"^(\\\\|//)[^\\/]+[\\/]|^[A-Za-z]:[\\/]")


# ---- path text ---------------------------------------------------------------------------------------------------

def _normalize(path: str) -> str:
    """The path as Power BI shows it in a message: '/' becomes '\\' and the UNC host is lower case."""
    p = path.replace("/", "\\")
    if p.startswith("\\\\"):
        host, _, rest = p[2:].partition("\\")
        return "\\\\" + host.lower() + ("\\" + rest if rest or "\\" in p[2:] else "")
    return p


def folder_path_text(path: str) -> str:
    """Folder Path of a folder: exactly one trailing backslash, '.' and '..' resolved, UNC host lower case (model.py)."""
    p = path.replace("/", "\\")
    unc = p.startswith("\\\\")
    body = p[2:] if unc else p
    out: list = []
    for s in body.split("\\"):
        if s == ".":
            continue
        if s == "..":
            if out and out[-1] != "":
                out.pop()
            continue
        out.append(s)
    while out and out[-1] == "":
        out.pop()
    if unc and out:
        out[0] = out[0].lower()
    return ("\\\\" if unc else "") + "\\".join(out) + "\\"


def _is_absolute(path: str) -> bool:
    return bool(_ABSOLUTE.match(path))


def _parent(path: str) -> str:
    p = path.replace("/", "\\").rstrip("\\")
    i = p.rfind("\\")
    return p[:i] if i > 0 else p


# ---- content types, kinds and extensions (model.py) ----------------------------------------------------------------

def extension(name: str, is_dir: bool) -> str:
    """.NET Path.GetExtension: from the last dot, original case; '' for folders and a trailing dot."""
    if is_dir:
        return ""
    i = name.rfind(".")
    if i < 0 or i == len(name) - 1:
        return ""
    return name[i:]


def sniff(head: bytes) -> str:
    if not head:
        return ""
    if head.startswith(b"PK\x03\x04"):
        return "application/x-zip-compressed"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/x-png"
    if head[:256].lower().lstrip().startswith((b"<html", b"<!doctype html")):
        return "text/html"
    if 0 in head:
        return "application/octet-stream"
    return "text/plain"


def kind_text(ctype: str, is_dir: bool) -> str:
    if is_dir:
        return "Folder"
    return {"text/csv": "CSV File", "text/plain": "Text File", "text/html": "HTML File",
            "application/json": "JSON File", "text/xml": "XML File"}.get(
        ctype, "Excel File" if (ctype.startswith("application/vnd.ms-excel") or "spreadsheetml" in ctype) else "File")


def _ticks(value) -> V.MValue:
    return V.Null() if value is None else V.DateTime(int(value))


# ---- rows ----------------------------------------------------------------------------------------------------------

def _attributes(entry: dict, ctype: str) -> V.Record:
    d = entry["is_dir"]
    values = {
        "Content Type": V.Text(""if d else ctype), "Kind": V.Text(kind_text(ctype, d)),
        "Size": V.Null() if d else V.Number(float(entry["size"])),
        "ReadOnly": V.Logical(bool(entry["readonly"])), "Hidden": V.Logical(bool(entry["hidden"])),
        "System": V.Logical(False), "Directory": V.Logical(d), "Archive": V.Logical(False), "Device": V.Logical(False),
        "Normal": V.Logical((not d) and not entry["hidden"] and not entry["readonly"]),
        "Temporary": V.Logical(False), "SparseFile": V.Logical(False), "ReparsePoint": V.Logical(False),
        "Compressed": V.Logical(False), "Offline": V.Logical(False), "NotContentIndexed": V.Logical(False),
        "Encrypted": V.Logical(False), "ChangeTime": _ticks(entry.get("mtime")),
        "SymbolicLink": V.Logical(False), "MountPoint": V.Logical(False),
    }
    return V.Record(tuple((name, values[name]) for name in ATTR_FIELDS))


def _head(provider, path: str) -> bytes:
    """The first 256 bytes for sniffing. A file the provider refuses (a link out of the folder, a fifo, a device) has
    no head: its Content Type is "" and its Content fails when it is read, the row stays."""
    try:
        return provider.read_head(path, 256)
    except MError:
        return b""


def _content_type(provider, child: str, entry: dict) -> str:
    """Content Type: the extension table first; a name outside the table is sniffed from its first 256 bytes (only
    those are read; the sniff is not a delivery of the content)."""
    if entry["is_dir"]:
        return ""
    ext = extension(entry["name"], False).lower()
    if ext in EXT_MIME:
        return EXT_MIME[ext]
    return sniff(_head(provider, child))


def _binary(provider, child: str, entry: dict, ctype: str) -> V.Binary:
    meta = V.Record((("Content.Type", V.Text(ctype)),
                     ("Content.Uri", V.Function((), lambda bound: V.Null())),
                     ("Content.Name", V.Text(entry["name"])),
                     ("Headers", V.Record(())), ("Request.Options", V.Null()), ("Response.Status", V.Null())))
    return V.Binary(provider.read_file(child), solid=True, meta=meta)


def _row(provider, folder_key: str, child: str, entry: dict, contents_mode: bool) -> tuple:
    d = entry["is_dir"]
    ctype = _content_type(provider, child, entry) if not d else ""
    if d:
        cell = V.Thunk(lambda c=child: _listing(provider, c, contents_mode=True))
    else:
        cell = V.Thunk(lambda c=child, e=entry, t=ctype: _binary(provider, c, e, t))
    return (cell, V.Text(entry["name"]), V.Text(extension(entry["name"], d)), _ticks(entry.get("atime")),
            _ticks(entry.get("mtime")), _ticks(entry.get("btime")), _attributes(entry, ctype),
            V.Text(folder_key))


def _table(rows: list, contents_mode: bool) -> V.Table:
    content_kind = "any" if contents_mode else "binary"
    columns = (("Content", content_kind), ("Name", "text"), ("Extension", "text"), ("Date accessed", "datetime"),
               ("Date modified", "datetime"), ("Date created", "datetime"), ("Attributes", "record"),
               ("Folder Path", "text"))
    return V.Table(columns, tuple(rows))


def _walk_files(provider, key: str, out: list) -> None:
    """Folder.Files: the files of a folder, then each subfolder in enumeration order, depth first."""
    entries = provider.list_dir(key)
    for e in entries:
        if not e["is_dir"]:
            out.append(_row(provider, key, key + e["name"], e, False))
    for e in entries:
        if e["is_dir"]:
            _walk_files(provider, key + e["name"] + "\\", out)


def _listing(provider, path: str, contents_mode: bool) -> V.Table:
    """Folder.Contents (one level, folders included, nested Folder.Contents tables) of a folder."""
    key = folder_path_text(path)
    rows = []
    for e in provider.list_dir(key):
        rows.append(_row(provider, key, key + e["name"], e, True))
    return _table(rows, True)


# ---- the functions -------------------------------------------------------------------------------------------------

def _text(value, what: str) -> str:
    value = V.force(value)
    if isinstance(value, V.Text):
        return value.value
    if isinstance(value, V.Null):
        raise MError("Expression.Error", "We cannot convert the value null to type Text.")
    if isinstance(value, V.Number):
        n = value.value
        raise MError("Expression.Error", f"We cannot convert the value {int(n) if n.is_integer() else n} to type Text.")
    raise MError("Expression.Error", f"The {what} argument is not text.")


def _checked_path(value, folder: bool) -> str:
    path = _text(value, "path")
    if path == "":
        raise MError("Expression.Error", "The path is not of a legal form.")
    if not _is_absolute(path):
        kind = "folder" if folder else "file"
        raise MError("DataFormat.Error", f"The supplied {kind} path must be a valid absolute path.")
    return path


def _refuse_options(options, function: str = "File.Contents") -> None:
    """Named options are not supported. An omitted, null or empty record is accepted."""
    if options is None:
        return
    options = V.force(options)
    if isinstance(options, V.Null):
        return
    if not isinstance(options, V.Record):
        raise MError("Expression.Error", "The options argument is not a record.")
    for name, value in options.fields:
        shown = V.force(value)
        text = "true" if isinstance(shown, V.Logical) and shown.value else (
            "false" if isinstance(shown, V.Logical) else (str(int(shown.value)) if isinstance(shown, V.Number) and shown.value.is_integer() else str(getattr(shown, "value", ""))))
        raise MError("DataSource.Error",
                     f"{function}: This function doesn't support the query option '{name}' with value '{text}'.")


def _file_contents(path_arg, options=None) -> V.MValue:
    path = _checked_path(path_arg, folder=False)
    _refuse_options(options)
    provider = F.current("File.Contents")
    kind = provider.kind(path)
    if kind is None:
        if provider.kind(_parent(path)) is None:
            raise MError("DataSource.NotFound", f"File or Folder: Could not find a part of the path '{_normalize(path)}'.")
        # PARQ1: the measured error carries the path as Detail (Parquet.Document answers show it)
        raise MError("DataSource.NotFound", f"File or Folder: Could not find file '{_normalize(path)}'.",
                     detail=V.Text(_normalize(path)))
    if kind == "dir":
        raise MError("Expression.Error", f"The path '{_normalize(path)}' is a folder path. A file path is expected.",
                     detail=V.Text(_normalize(path)))
    name = path.replace("/", "\\").rsplit("\\", 1)[-1]
    head = provider.read_head(path, 256)
    ctype = EXT_MIME.get(extension(name, False).lower()) or sniff(head)
    meta = V.Record((("Content.Type", V.Text(ctype)), ("Content.Uri", V.Function((), lambda bound: V.Null())),
                     ("Content.Name", V.Text(name)), ("Headers", V.Record(())), ("Request.Options", V.Null()),
                     ("Response.Status", V.Null())))
    return V.Binary(provider.read_file(path), solid=True, meta=meta)


def _folder_check(path: str, provider) -> None:
    kind = provider.kind(folder_path_text(path))
    if kind is None:
        shown = _normalize(path).rstrip("\\")
        message = f"We couldn't find the folder '{shown}\\*'."
        # the measured record: Detail is the folder text, Message.Format "#{0}: #{1}" with the two parts
        raise MError("DataSource.NotFound", f"File or Folder: {message}", detail=V.Text(shown),
                     fmt="#{0}: #{1}", params=(V.Text("File or Folder"), V.Text(message)), code="10478")
    if kind == "file":
        shown = _normalize(path).rstrip("\\")
        raise MError("DataSource.Error",
                     f"We got the IO error '267' while trying to access the path '{shown}\\*'.")


def _folder_files(path_arg, options=None) -> V.MValue:
    path = _checked_path(path_arg, folder=True)
    _refuse_options(options, "Folder.Files")
    provider = F.current("Folder.Files")
    _folder_check(path, provider)
    rows: list = []
    _walk_files(provider, folder_path_text(path), rows)
    return _table(rows, False)


def _folder_contents(path_arg, options=None) -> V.MValue:
    path = _checked_path(path_arg, folder=True)
    _refuse_options(options, "Folder.Contents")
    provider = F.current("Folder.Contents")
    _folder_check(path, provider)
    return _listing(provider, path, contents_mode=True)


def _option_arg(bound: list) -> object:
    return bound[1] if len(bound) > 1 else None


def _current_workbook(bound: list) -> V.MValue:
    """Excel.CurrentWorkbook(): the workbook of the file that holds the query; a query has no workbook, so no rows."""
    return V.Table((("Content", "any"), ("Name", "text")), ())


def _shape_table(bound: list) -> V.MValue:
    """Excel.ShapeTable(table): the table itself; its options record is an explicit gap."""
    if len(bound) > 1 and bound[1] is not None and not isinstance(V.force(bound[1]), V.Null):
        raise MError("Expression.Error", "Excel.ShapeTable options are not supported by this engine yet.")
    return V.force(bound[0])


def _relationships(bound: list) -> V.MValue:
    raise MError("Expression.Error", "The function Tables.GetRelationships is not supported by this engine yet.")


FILE_FOLDER_GLOBALS = {
    "Excel.CurrentWorkbook": V.Function((), _current_workbook),
    "Excel.ShapeTable": V.Function((V.ParamSpec("table"), V.ParamSpec("options", None, True)), _shape_table),
    "Tables.GetRelationships": V.Function((V.ParamSpec("table"), V.ParamSpec("options", None, True)), _relationships),
    "File.Contents": V.Function((V.ParamSpec("path"), V.ParamSpec("options", None, True)),
                                lambda bound: _file_contents(bound[0], _option_arg(bound))),
    "Folder.Files": V.Function((V.ParamSpec("path"), V.ParamSpec("options", None, True)),
                               lambda bound: _folder_files(bound[0], _option_arg(bound))),
    "Folder.Contents": V.Function((V.ParamSpec("path"), V.ParamSpec("options", None, True)),
                                  lambda bound: _folder_contents(bound[0], _option_arg(bound))),
}
