"""UX26.B1 the whole path from the file (plan section 37.3, TRACK B): file -> import -> step -> Close & Apply -> model.

The expected values are plain Python on the 12 synthetic rows; nothing here imports analytics_studio to make them.
60 paths, each with the stages E (editor preview after the step) and M (Data view after Close & Apply) = 120 cases.
"""

from __future__ import annotations

from datetime import date, datetime

COLUMNS = ["Num", "City", "Qty", "Price", "Day", "At", "Flag", "Bad"]
TYPES = {"Num": "whole_number", "City": "text", "Qty": "whole_number", "Price": "decimal_number",
         "Day": "date", "At": "datetime", "Flag": "boolean", "Bad": "text"}
# blank = None; the text forms are the ones written into the files
_RAW = """\
1|Oslo|3|1.5|2026-01-05|2026-01-05T08:30:00|true|5
2|Rome|5|2.25|2026-01-06|2026-01-06T13:45:30|false|7
3|Oslo|3|1.5|2026-01-05|2026-01-05T08:30:00|true|n/a
4|Bern|8|10.75|2026-02-10|2026-02-10T09:15:00|true|2
5||2|4.5|2026-02-11|2026-02-11T10:00:00|false|9
6|Rome||0.5|2026-03-01|2026-03-01T11:20:00|true|1
7|Bern|12||2026-03-02|2026-03-02T12:00:00|false|4
8|Oslo|7|3.5||2026-03-03T07:05:00|true|6
9|Rome|1|2.5|2026-03-02||false|8
10|Bern|4|6.25|2026-04-15|2026-04-15T16:40:00||3
11|Oslo|30|100.5|2026-04-15|2026-04-15T18:00:00|true|10
12|Rome|5|2.25|2026-01-06|2026-01-06T13:45:30|false|11"""
_APPEND = """\
13|Oslo|9|7.75|2026-05-01|2026-05-01T08:00:00|false|12
14|||||||"""

KINDS = ["csv", "xlsx", "json", "xml", "folder"]
STEPS = ["none", "type", "replace", "filter", "dedupe", "sort", "unpivot", "group", "append", "merge"]
TARGETS = ["Qty", "Price", "Day", "At", "Flag", "City"]


def value(text: str, kind: str):
    if text == "":
        return None
    if kind == "whole_number":
        return int(text)
    if kind == "decimal_number":
        return float(text)
    if kind == "date":
        return date.fromisoformat(text)
    if kind == "datetime":
        return datetime.fromisoformat(text)
    if kind == "boolean":
        return text == "true"
    return text


def table(raw: str, file_kind: str) -> list[dict]:
    """The rows as typed values. An empty text cell stays "" in csv and folder; elsewhere it is a null."""
    rows = []
    for line in raw.splitlines():
        row = {name: value(text, TYPES[name]) for name, text in zip(COLUMNS, line.split("|"))}
        if file_kind in ("csv", "folder"):
            for name in ("City", "Bad"):
                row[name] = row[name] or ""
        rows.append(row)
    return rows


def paths() -> list[tuple[str, str, str]]:
    out = []
    for k, kind in enumerate(KINDS):
        for s, step in enumerate(STEPS):
            out.append((kind, step, TARGETS[(s + k) % 6]))
    out += [(kind, "badtype", "Bad") for kind in KINDS]
    out += [(kind, "repmerge", "Qty") for kind in KINDS]
    return out


def labels(rows: list[dict], key: str) -> dict:
    out: dict = {}
    for row in rows:
        if row[key] not in (None, "") and row[key] not in out:
            out[row[key]] = f"L{len(out) + 1}"
    return out


ERROR = "<error>"


def expected(kind: str, step: str, target: str) -> dict:
    """{"names", "types" (None = not asked), "rows" (lists), "key" (column of a sort, ties compare as a set),
    "read" (columns the step reads: they must hold values, not text)}"""
    rows = table(_RAW, kind)
    names = list(COLUMNS)
    types = dict(TYPES)
    if kind == "folder":
        for index, row in enumerate(rows):
            row["Source.Name"] = "a.csv" if index < 7 else "b.csv"
        names = ["Source.Name", *names]
        types["Source.Name"] = "text"
    read = [target]
    key = None
    cannot: dict = {}  # column -> why its type is not asked
    first = rows[0][target]
    if step == "none":
        read = []
    elif step == "type":
        if target == "City":
            types["Num"], read = "text", ["Num"]
            for row in rows:
                row["Num"] = str(row["Num"])
        else:
            new = {"Qty": "decimal_number", "Price": "whole_number", "Day": "datetime", "At": "date",
                   "Flag": "whole_number"}[target]
            types[target] = new
            for row in rows:
                v = row[target]
                if v is None:
                    continue
                if target == "Qty":
                    row[target] = float(v)
                elif target == "Price":
                    row[target] = round(v)  # halves to even (c0609)
                elif target == "Day":
                    row[target] = datetime(v.year, v.month, v.day)
                elif target == "At":
                    row[target] = v.date()  # c0599
                else:
                    row[target] = int(v)  # c0603
    elif step == "badtype":
        types["Bad"] = "whole_number"
        for row in rows:
            row["Bad"] = int(row["Bad"]) if row["Bad"].isdigit() else ERROR
    elif step == "replace":
        new = False if target == "Flag" else rows[3][target]
        for row in rows:
            if row[target] == first:
                row[target] = new
    elif step == "filter":
        rows = [row for row in rows if row[target] == first]
    elif step == "dedupe":
        seen: set = set()
        rows = [row for row in rows if not (row[target] in seen or seen.add(row[target]))]
    elif step == "sort":
        blank = [row for row in rows if row[target] in (None, "")]
        rows = sorted((r for r in rows if r[target] not in (None, "")), key=lambda r: r[target], reverse=True) + blank
        key = target
    elif step == "unpivot":
        second = TARGETS[(TARGETS.index(target) + 1) % 6]
        pair = [name for name in names if name in (target, second)]
        read = pair
        others = [name for name in names if name not in pair]
        out = []
        for row in rows:
            for name in pair:
                if row[name] is not None:
                    out.append({**{n: row[n] for n in others}, "Attribute": name, "Value": row[name]})
        rows, names = out, [*others, "Attribute", "Value"]
        types["Attribute"], types["Value"] = "text", None
        cannot["Value"] = "no saved Power BI answer for the type of an unpivot Value column of two types"
    elif step == "group":
        read = [target, "Num"]
        sums: dict = {}
        for row in rows:
            sums[row[target]] = sums.get(row[target], 0) + row["Num"]
        rows = [{target: k, "Total": v} for k, v in sums.items()]
        names = [target, "Total"]
        types["Total"] = None  # the value is compared
        cannot["Total"] = "no saved Power BI answer for the type Group By gives a Sum of a whole number column"
    elif step == "append":
        read = []
        extra = table(_APPEND, kind)
        if kind == "folder":
            for row in extra:
                row["Source.Name"] = "c.csv"
        rows = rows + extra
    elif step == "typemerge":  # seed case 37.2.1: Change Type on the LEFT key only, then Merge
        found = labels(rows, target)
        types["Qty"], read = "decimal_number", ["Qty"]
        for row in rows:
            row["Label"] = found.get(row["Qty"])
            row["Qty"] = None if row["Qty"] is None else float(row["Qty"])
        names = [*names, "Label"]
        types["Label"] = "text"
    elif step == "typeappend":  # seed case 37.2.1: Change Type on one side only, then Append
        extra = table(_APPEND, kind)
        if kind == "folder":
            for row in extra:
                row["Source.Name"] = "c.csv"
        rows = rows + extra
        types["Qty"], read = None, ["Qty"]  # the values are compared
        cannot["Qty"] = "no saved Power BI answer for the type of a whole number column appended to a decimal one"
    elif step in ("merge", "repmerge"):
        found = labels(rows, target)
        if step == "repmerge":
            for row in rows:
                if row["Qty"] == 3:
                    row["Qty"] = 4
        for row in rows:
            row["Label"] = found.get(row[target])
        names = [*names, "Label"]
        types["Label"] = "text"
    return {"names": names, "types": [types[name] for name in names],
            "rows": [[row[name] for name in names] for row in rows], "key": key, "read": read,
            "cannot_ask": cannot}


# --------------------------------------------------------------------------- the files
import json
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


def _cells(raw: str) -> list[dict]:
    return [dict(zip(COLUMNS, line.split("|"))) for line in raw.splitlines()]


def _csv(path: Path, cells: list[dict], names=None) -> None:
    names = names or list(cells[0])
    path.write_text("".join(",".join(r) + "\n" for r in [names, *[[c[n] for n in names] for c in cells]]), "utf-8")


def _native(cell: dict) -> dict:
    out = {}
    for name, text in cell.items():
        kind = TYPES.get(name, "text")
        out[name] = None if text == "" else text if kind in ("date", "datetime") else value(text, kind)
    return out


def write(folder: Path, stem: str, kind: str, cells: list[dict], split: int | None = 7) -> Path:
    """One source of the given kind; `cells` are the texts of a row by column."""
    names = list(cells[0])
    if kind == "csv":
        _csv(folder / f"{stem}.csv", cells, names)
        return folder / f"{stem}.csv"
    if kind == "folder":
        out = folder / stem
        out.mkdir()
        if split is None:
            _csv(out / "c.csv", cells, names)
        else:
            _csv(out / "a.csv", cells[:split], names)
            _csv(out / "b.csv", cells[split:], names)
        return out
    if kind == "xlsx":
        import openpyxl

        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Data"
        sheet.append(names)
        for cell in cells:
            sheet.append([value(cell[n], TYPES.get(n, "text")) for n in names])
        book.save(folder / f"{stem}.xlsx")
        return folder / f"{stem}.xlsx"
    if kind == "json":
        (folder / f"{stem}.json").write_text(json.dumps([_native(c) for c in cells]), "utf-8")
        return folder / f"{stem}.json"
    body = "".join(
        "<row>" + "".join(f"<{n}>{c[n]}</{n}>" for n in names if c[n] != "") + "</row>" for c in cells)
    (folder / f"{stem}.xml").write_text(f'<?xml version="1.0" encoding="utf-8"?><rows>{body}</rows>', "utf-8")
    return folder / f"{stem}.xml"


def _text_of_value(v) -> str:
    """The text a user types into a dialog for a value of the 12 rows."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, datetime):
        return v.isoformat()
    return str(v)


# --------------------------------------------------------------------------- driving the real app
SOURCE = {"csv": "Text/CSV", "xlsx": "Excel Workbook", "json": "JSON", "xml": "XML", "folder": "Folder"}


def load(d, path: Path, kind: str) -> None:
    from journeys import common

    d.click("name=ribbonCommandPrimary_data.openPicker")
    d.files(path)
    d.wait("visible", f"name=getDataSource_{SOURCE[kind]}", timeout=20)
    d.click(f"name=getDataSource_{SOURCE[kind]}")
    d.click("name=getDataConnectButton")
    d.wait("idle", timeout=30)
    if kind == "folder":
        d.click("text=Preview combined data")
        d.wait("idle", timeout=30)
        d.click("window=Combine files from folder text=Load")
        d.wait("idle", timeout=30)
        if "navigatorLoadButton" not in common.text_of(d):
            return
    else:
        d.wait("visible", "name=navigatorLoadButton", timeout=30)
    d.click("name=navigatorLoadButton")
    d.wait("idle", timeout=30)


def state(d) -> dict:
    return d.pq_state(max_rows=200, full=True)


def select(d, *names: str) -> None:
    s = d.pq_state(1)
    for n, name in enumerate(names):
        d.click("class=_PowerQueryProfileHeader", offset=(s["col_x"][s["headers"].index(name)] + 30, 20),
                modifiers=["ctrl"] if n else [])
        d.wait("idle")


def ribbon(d, tab: str, name: str) -> None:
    from journeys import common

    common.click_tab(d, tab)
    d.click(f"name={name}")
    d.wait("idle")


def ok(d, name: str = "powerQueryOperationOkButton") -> None:
    d.click(f"name={name}")
    d.wait("gone", f"name={name}", timeout=30)
    d.wait("idle")


def change_type(d, column: str, label: str) -> None:
    select(d, column)
    ribbon(d, "Home", "powerQueryDataTypeButton")
    d.click(f"name=menu_action:{label}")
    d.wait("idle")
    if "messageBoxButton_" in d.snapshot(findings=False, contrast=False)["text"]:
        d.click("text=Replace current")
        d.wait("idle")


def replace(d, column: str, find: str, new: str) -> None:
    select(d, column)
    ribbon(d, "Home", "powerQueryCommand_replace_value")
    d.type("name=replaceValuesFind", find, clear=True)
    d.type("name=replaceValuesWith", new, clear=True)
    ok(d, "replaceValuesOkButton")


def combine(d, button: str, key: str | None = None) -> None:
    from journeys import common
    from daily.ui import combo_pick

    common.click_tab(d, "Home")
    d.click(f"name={button}")
    d.wait("visible", "text=Create query", timeout=30)
    if key:  # the dialog proposes the first common column; a folder shares Source.Name too
        for index in (3, 4):
            combo_pick(d, f"window=Merge queries class=QComboBox index={index}", key)
    d.click("class=QPushButton text=Create query")
    d.wait("gone", "text=Create query", timeout=30)
    d.wait("idle")


def do_step(d, kind: str, step: str, target: str, want: dict) -> None:
    from daily.ui import combo_pick

    rows = table(_RAW, kind)
    first = rows[0].get(target)
    if step == "type":
        if target == "City":
            change_type(d, "Num", "Text")
        else:
            change_type(d, target, {"Qty": "Decimal Number", "Price": "Whole Number", "Day": "Date/Time",
                                    "At": "Date", "Flag": "Whole Number"}[target])
    elif step == "badtype":
        change_type(d, "Bad", "Whole Number")
    elif step == "replace":
        new = False if target == "Flag" else rows[3][target]
        replace(d, target, _text_of_value(first), _text_of_value(new))
    elif step == "filter":
        select(d, target)
        ribbon(d, "Transform", "powerQueryCommand_filter_rows")
        d.wait("visible", "name=powerQueryStep_value_edit", timeout=30)
        combo_pick(d, "powerQueryStep_column_combo", target)
        combo_pick(d, "powerQueryStep_option_combo", "Equals")
        d.type("name=powerQueryStep_value_edit", _text_of_value(first), clear=True)
        ok(d)
    elif step == "dedupe":
        s = d.pq_state(1)
        d.click("class=_PowerQueryProfileHeader", offset=(s["col_x"][s["headers"].index(target)] + 30, 20),
                button="right")
        d.wait("idle")
        d.click("name=menu_action:Remove Duplicates")
        d.wait("idle")
    elif step == "sort":
        select(d, target)
        ribbon(d, "Home", "powerQuerySortDescendingButton")
    elif step == "unpivot":
        select(d, *[n for n in d.pq_state(1)["headers"] if n in want["read"]])
        ribbon(d, "Transform", "powerQueryCommand_unpivot_columns")
    elif step == "group":
        select(d, target)
        ribbon(d, "Home", "powerQueryCommand_group_by")
        d.wait("visible", "name=groupByOkButton", timeout=30)
        combo_pick(d, "groupByColumnCombo_0", target)
        d.type("name=groupByNewName_0", "Total", clear=True)
        combo_pick(d, "groupByOperation_0", "Sum")
        combo_pick(d, "groupByAggColumn_0", "Num")
        ok(d, "groupByOkButton")
    elif step in ("append", "typeappend"):
        if step == "typeappend":
            change_type(d, "Qty", "Decimal Number")
        combine(d, "powerQueryAppendQueriesButton")
    elif step in ("merge", "repmerge", "typemerge"):
        if step == "typemerge":
            change_type(d, "Qty", "Decimal Number")
        if step == "repmerge":
            replace(d, "Qty", "3", "4")
        combine(d, "powerQueryMergeQueriesButton", target)


def run_path(tmp: Path, kind: str, step: str, target: str) -> dict:
    from journeys import common
    from studio_drive import StudioDriver
    from daily.ui import data_view

    want = expected(kind, step, target)
    source = write(tmp, "main", kind, _cells(_RAW))
    second = None
    if step in ("append", "typeappend"):
        second = write(tmp, "extra", kind, _cells(_APPEND), split=None)
    elif step in ("merge", "repmerge", "typemerge"):
        found = labels(table(_RAW, kind), target)
        raw = {value(c[target], TYPES[target]): c[target] for c in _cells(_RAW) if c[target]}
        second = write(tmp, "extra", kind, [{target: raw[k], "Label": v} for k, v in found.items()], split=1)
    out: dict = {"want": want}
    d = StudioDriver(out=tmp / "_app", session=tmp / "_app" / "session.json")
    d.start()
    try:
        d.resize(2600, 1300)
        load(d, source, kind)
        if second is not None:
            load(d, second, kind)
        common.click_named(d, "ribbonTab_Home")
        d.click("name=ribbonCommand_data.transform")
        d.wait("visible", "name=powerQueryCloseApplyButton", timeout=60)
        d.resize(2600, 1100, target=f"window={state(d)['title']}")
        d.wait("idle")
        queries = state(d)["queries"]
        d.click(f"name=powerQueryQueriesList item={queries[0]}")
        d.wait("idle")
        do_step(d, kind, step, target, want)
        out["E"] = state(d)
        name = out["E"]["query_name"]
        common.click_tab(d, "Home")
        d.click("name=powerQueryCloseApplyButton")
        d.wait("gone", "name=powerQueryCloseApplyButton", timeout=60)
        d.wait("idle", timeout=30)
        for _ in range(3):  # a click that only closes a ribbon menu left open does not reach the button
            d.click("name=workspaceNavigationButton_Data")
            d.wait("idle")
            if "dataViewWorkspace" in d.snapshot(findings=False, contrast=False)["text"]:
                break
        view = data_view(d, name if second is not None else None)
        out["M"] = view
    except Exception:
        try:
            shots = Path(os.environ.get("UX26_SHOTS") or Path(tempfile.gettempdir()) / "ux26_shots")
            shots.mkdir(parents=True, exist_ok=True)
            d.shot(shots / f"{kind}-{step}-{target}.png")
        except Exception:  # noqa: BLE001
            pass
        raise
    finally:
        d.stop()
    return out


# --------------------------------------------------------------------------- comparing
def _parse_iso(text: str, kind: str):
    if kind == "date":
        return date.fromisoformat(text)
    return datetime.fromisoformat(text)


def e_value(cell: dict, kind: str | None):
    """A preview cell (python type name and str(value)) as a value of the expected type."""
    t, v = cell["t"], cell["v"]
    if t == "NoneType":
        return None
    if "Error" in t:
        return ERROR
    if t == "bool":
        return v == "True"
    if t in ("int",):
        return int(v)
    if t in ("float", "Decimal"):
        return float(v)
    if t == "date":
        return date.fromisoformat(v)
    if t == "datetime":
        return datetime.fromisoformat(v)
    return v


def same(got, want) -> bool:
    if isinstance(want, bool) or isinstance(got, bool):
        return type(got) is type(want) and got == want
    if isinstance(want, datetime) or isinstance(got, datetime):
        return type(got) is type(want) and got == want
    if isinstance(want, (int, float)):
        return isinstance(got, (int, float)) and abs(got - want) < 1e-9
    return type(got) is type(want) and got == want


def read_text(text: str, kind: str, typed_step: bool):
    """The value of a text cell of a table without a step on the column (the known contract)."""
    if text == "":
        return None
    low = text.lower()
    try:
        if kind == "boolean":
            return {"true": True, "false": False}[low]
        return value(text, kind)
    except (ValueError, KeyError):
        return text


def _column_kind(want: dict, name: str, row: list) -> str:
    if name == "Value":
        return TYPES[row[want["names"].index("Attribute")]]
    if name == "Total" or (name == "Qty" and want["types"][want["names"].index(name)] is None):
        return "decimal_number"
    return want["types"][want["names"].index(name)] or "text"


def _key(row):
    return repr(row)


def check_names(got_names: list[str], want: dict) -> list[str]:
    """The app's names for the expected ones: a merged Label may carry the right table's prefix."""
    out = []
    for name in got_names:
        out.append("Label" if name == "Label" or name.endswith(".Label") else name)
    return out


def compare(want: dict, names: list[str], cells: list[list], convert) -> str:
    names = check_names(names, want)
    extra = [n for n in names if "Label" in want["names"] and n not in want["names"] and "." in n]  # only Label is expanded
    order = [n for n in names if n not in extra]
    if sorted(order) != sorted(want["names"]):
        return f"names {names} != {want['names']}"
    if len(cells) != len(want["rows"]):
        return f"{len(cells)} rows, expected {len(want['rows'])}"
    got = []
    for row in cells:
        got.append([row[names.index(n)] for n in want["names"]])
    wanted = want["rows"]
    if want["key"] is not None:
        k = want["names"].index(want["key"])
        # the order of the keys is checked; rows of one key compare as a set
        gk = [repr(convert(r[k], _column_kind(want, want["key"], w), want["key"])) for r, w in zip(got, wanted)]
        wk = [repr(None if w[k] == "" else w[k]) for w in wanted]
        if [x.replace("''", "None") for x in gk] != wk:
            return f"sort order {gk} != {wk}"
        got = sorted(got, key=lambda r: repr(r[0 if want['names'][0] == 'Num' else 1]))
        wanted = sorted(wanted, key=lambda r: repr(str(r[0 if want['names'][0] == 'Num' else 1])))
        got = sorted(got, key=lambda r: str(convert(r[want['names'].index('Num')], "whole_number", "Num")))
        wanted = sorted(wanted, key=lambda r: str(r[want['names'].index('Num')]))
    bad = []
    for i, (g, w) in enumerate(zip(got, wanted), 1):
        for name, gc, wc in zip(want["names"], g, w):
            value_ = convert(gc, _column_kind(want, name, w), name)
            if not same(value_, wc):
                bad.append(f"row {i} {name}: {value_!r} != {wc!r}")
    return "; ".join(bad[:5])


def check_e(want: dict, shown: dict, open_: tuple = (None, None), seen: set | None = None) -> str:
    """open_ = (column of OI-681, column of OI-682): only that symptom is let through, and noted in `seen`."""
    loaded, head = open_
    seen = set() if seen is None else seen

    def convert(cell, kind, name):
        got = e_value(cell, kind)
        column = "Value" if name == "Value" else name
        typed_read = column in want["read"] or name == "Value"
        if kind == "text":
            return got
        if name == loaded and isinstance(got, str) and got != ERROR:
            seen.add("OI-681")  # the loaded text instead of the value; another value still differs below
            return read_text(got, kind, False)
        if isinstance(got, str) and got != ERROR and not typed_read:
            return read_text(got, kind, False)
        if got == "" and not typed_read:
            return None
        return got

    problems = []
    names = check_names(shown["headers"], want)
    for name, kind in zip(want["names"], want["types"]):
        if kind is None or name not in names:
            continue
        got = shown["types"][names.index(name)]
        if name == head and kind == "text" and got == "whole_number":
            seen.add("OI-682")
        elif got != kind:
            problems.append(f"type of {name}: {got!r} != {kind!r}")
    rows = compare(want, shown["headers"], shown["rows"], convert)
    return "; ".join(([rows] if rows else []) + problems[:4])


TYPE_WORDS = {"whole_number": "whole", "decimal_number": "decimal", "date": "date", "datetime": "date/time",
              "boolean": "true/false", "text": "text"}
DATE_FORMS = ["%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y", "%d-%m-%Y", "%d %b %Y", "%b %d, %Y", "%Y-%m-%dT%H:%M:%S",
              "%Y-%m-%d %H:%M:%S", "%m/%d/%Y %I:%M:%S %p", "%d/%m/%Y %H:%M:%S", "%d %b %Y %H:%M", "%Y-%m-%d %H:%M",
              "%d/%m/%Y %H:%M", "%d-%m-%Y %H:%M:%S", "%d %b %Y %H:%M:%S"]


def check_m(want: dict, view, kind: str) -> str:
    names = check_names(view.names, want)
    problems = []
    for name, ctype in zip(want["names"], want["types"]):
        if ctype is None or name not in names:
            continue
        got = view.headers[names.index(name)][1]
        low = got.lower()
        word = TYPE_WORDS[ctype]
        good = {"whole": "whole" in low or "integer" in low, "decimal": "decimal" in low,
                "date": "date" in low and "time" not in low, "date/time": "date" in low and "time" in low,
                "true/false": "true" in low or "bool" in low, "text": "text" in low}[word]
        if not good:
            problems.append(f"type of {name}: {got!r} != {ctype!r}")
    if view.total_rows not in (-1, len(view.rows)):
        problems.append(f"only {len(view.rows)} of {view.total_rows} rows are on show")

    def convert(text, ctype, name):
        if ctype == "text":
            return text
        if text in ("", "(Blank)", "null"):
            return None
        if text.lower() in ("error", "#error") or text.startswith("Error"):
            return ERROR
        try:
            if ctype in ("whole_number", "decimal_number"):
                number = float(text.replace(",", ""))
                return int(number) if ctype == "whole_number" and number.is_integer() else number
            if ctype == "boolean":
                return {"true": True, "false": False}[text.lower()]
            for form in DATE_FORMS:
                try:
                    got = datetime.strptime(text, form)
                except ValueError:
                    continue
                if ctype == "date" and "%H" not in form and "%I" not in form:
                    return got.date()
                if ctype == "datetime" and ("%H" in form or "%I" in form):
                    return got
        except (ValueError, KeyError):
            pass
        return text

    wanted = {**want, "rows": [[None if v == ERROR else v for v in row] for row in want["rows"]]}
    if kind != "folder":
        pass
    for row in wanted["rows"]:  # a blank text cell shows nothing
        for i, ctype in enumerate(wanted["types"]):
            if ctype == "text" and row[i] is None:
                row[i] = ""
    rows = compare(wanted, view.names, view.rows, convert)
    return "; ".join(([rows] if rows else []) + problems[:4])


# --------------------------------------------------------------------------- the table
_OPEN_ROWS = {
    "OI-681": "the preview keeps a typed cell as its loaded text after sort, filter, replace, duplicates, or after Change Type on one side then Append (XML, folder) (rank 2)",
    "OI-682": "the preview header says Whole number for a text column; the model says Text (rank 2)",
}
# case id -> (column with the OI-681 symptom, column with the OI-682 symptom); stage E only, stage M passes for each
OPEN: dict[str, tuple] = {}


def cannot_ask(want: dict, case: str, subtests) -> None:
    """A type nothing decides: printed and counted as a skip, never a pass."""
    for name, why in want["cannot_ask"].items():
        with subtests.test(cannot_ask=name):
            print(f"CANNOT-ASK {case} type of {name}: {why}")
            pytest.skip(f"CANNOT-ASK type of {name}: {why}")


def assert_stage(case: str, want: dict, shown: dict) -> None:
    """Stage E. An OPEN case xfails only for its named symptoms, and fails when one of them is gone."""
    seen: set = set()
    columns = OPEN.get(case, (None, None))
    result = check_e(want, shown, columns, seen)
    print(f"STAGE {case} {'FAIL ' + result if result else 'OPEN ' + str(sorted(seen)) if seen else 'PASS'}")
    assert not result, result
    if case in OPEN:
        named = {row for row, column in zip(_OPEN_ROWS, columns) if column}
        assert seen == named, f"OPEN names {sorted(named)}, seen {sorted(seen)}: update OPEN"
        pytest.xfail("; ".join(f"{row}: {_OPEN_ROWS[row]}" for row in sorted(named)))


@pytest.mark.parametrize("kind,step,target", paths(), ids=["-".join(p) for p in paths()])
def test_path(kind, step, target, tmp_path, subtests):
    out = run_path(tmp_path, kind, step, target)
    name = f"{kind}-{step}-{target}"
    cannot_ask(out["want"], name, subtests)
    with subtests.test(stage="E"):
        assert_stage(f"{name}-E", out["want"], out["E"])
    with subtests.test(stage="M"):
        result = check_m(out["want"], out["M"], kind)
        print(f"STAGE {name}-M {'FAIL ' + result if result else 'PASS'}")
        assert not result, result


@pytest.mark.parametrize("kind", KINDS)
def test_change_type_on_one_merge_key(kind, tmp_path, subtests):
    out = run_path(tmp_path, kind, "typemerge", "Qty")
    with subtests.test(stage="E"):
        assert_stage(f"{kind}-typemerge-Qty-E", out["want"], out["E"])
    with subtests.test(stage="M"):
        assert not check_m(out["want"], out["M"], kind)


@pytest.mark.parametrize("kind", KINDS)
def test_change_type_on_one_append_side(kind, tmp_path, subtests):
    out = run_path(tmp_path, kind, "typeappend", "Qty")
    cannot_ask(out["want"], f"{kind}-typeappend-Qty", subtests)
    with subtests.test(stage="E"):
        assert_stage(f"{kind}-typeappend-Qty-E", out["want"], out["E"])
    with subtests.test(stage="M"):
        assert not check_m(out["want"], out["M"], kind)


# --------------------------------------------------------------------------- python3 tests/test_ux26_b1_path_import.py [filter ...]
def all_cases() -> list[tuple[str, str, str]]:
    return paths() + [(kind, step, "Qty") for step in ("typemerge", "typeappend") for kind in KINDS]


def judge_case(out: dict, kind: str, case: str = "") -> dict[str, tuple[str, str]]:
    """Stage -> (PASS / FAIL, why) of one run_path result."""
    found = {"E": check_e(out["want"], out["E"], OPEN.get(f"{case}-E", (None, None))), "M": check_m(out["want"], out["M"], kind)}
    return {stage: ("FAIL" if why else "PASS", why) for stage, why in found.items()}


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor

    root = Path(__file__).resolve().parent.parent
    sys.path[:0] = [str(root), str(root / "tools")]
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    chosen = [c for c in all_cases() if not sys.argv[1:] or any(w in "-".join(c) for w in sys.argv[1:])]
    counts = {stage: {"PASS": 0, "FAIL": 0, "CANNOT-ASK": 0} for stage in ("E", "M")}
    with tempfile.TemporaryDirectory() as work, ProcessPoolExecutor(int(os.environ.get("UX26_B1_JOBS", "2"))) as pool:
        jobs = {}
        for case in chosen:
            (folder := Path(work) / "-".join(case)).mkdir()
            jobs[case] = pool.submit(run_path, folder, *case)
        for case, job in jobs.items():
            name = "-".join(case)
            try:
                out = job.result(timeout=600)
                judged = judge_case(out, case[0], name)
                for column, why in out["want"]["cannot_ask"].items():
                    counts["E"]["CANNOT-ASK"] += 1
                    print(f"{name} CANNOT-ASK type of {column}: {why}", flush=True)
            except Exception as exc:  # noqa: BLE001
                judged = {stage: ("FAIL", f"{type(exc).__name__}: {exc}") for stage in counts}
            for stage, (status, why) in judged.items():
                counts[stage][status] += 1
                if why:
                    print(f"{name} {stage} {status}: {why}", flush=True)
    for stage, row in counts.items():
        print(stage, row, flush=True)
