"""UX26.A1 whole-path table, track A (plan section 37.3): step -> model -> chart (C) -> save, New, Open (O) -> Refresh (R).

36 paths x 3 stages = 108 cases, every one through the real app (tools/studio_drive.py). The expected values are plain
Python on the 12 synthetic rows below (step, then group, then sum); nothing of analytics_studio is imported.
`python3 tests/test_ux26_a1_path_chart.py` prints PASS / FAIL / CANNOT-ASK by stage."""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

# ------------------------------------------------------------------------------------------------- the synthetic rows
COLUMNS = ["Num", "City", "Qty", "Price", "Day", "At", "Flag", "Bad"]
_RAW = """1|Oslo|3|1.5|2026-01-05|2026-01-05T08:30:00|true|5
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
APPENDED = """13|Oslo|9|7.75|2026-05-01|2026-05-01T08:00:00|false|12
14|||||||"""
ADDED = "15|Bern|6|1.25|2026-01-05|2026-01-05T08:30:00|true|13"


def _value(column: str, text: str):
    if text == "":
        return None
    if column in ("Num", "Qty"):
        return int(text)
    if column == "Price":
        return float(text)
    if column == "Day":
        return dt.date.fromisoformat(text)
    if column == "At":
        return dt.datetime.fromisoformat(text)
    if column == "Flag":
        return text == "true"
    if column == "Bad":
        return int(text) if text.isdigit() else text
    return text


def _rows(block: str) -> list[dict]:
    return [{c: _value(c, t) for c, t in zip(COLUMNS, line.split("|"))} for line in block.splitlines()]


def base_rows(changed: bool) -> list[dict]:
    rows = _rows(_RAW)
    if changed:  # the changed file of stage R: row 4 gets Qty 80 and Price 20.75, row 15 is added at the end
        rows[3].update(Qty=80, Price=20.75)
        rows += _rows(ADDED)
    return rows


KINDS = ["csv", "xlsx", "json", "xml", "folder"]
STEPS = ["none", "type", "replace", "group", "append", "merge"]
CHARTS = [  # v: visual type, category, value, merge key
    ("bar", "City", "Qty", "City"),
    ("column", "Flag", "Price", "Flag"),
    ("bar", "Qty", "Num", "Qty"),
    ("line", "Day", "Qty", "Day"),
    ("line", "At", "Price", "At"),
    ("card", None, "Price", "Price"),
]
CHANGE = [("Qty", "Decimal Number"), ("Flag", "Whole Number"), ("Qty", "Text"), ("Day", "Date/Time"), ("At", "Date"), ("Bad", "Whole Number")]
REPLACE = [("City", "Oslo", "Paris"), ("Flag", "true", "false"), ("Qty", "3", "30"), ("Day", "2026-01-05", "2026-01-06"),
           ("At", "2026-01-05T08:30:00", "2026-01-06T13:45:30"), ("Price", "1.5", "2.5")]
PATHS = [(v, t) for v in range(6) for t in range(6)]
STAGES = ["C", "O", "R"]


def path_id(v: int, t: int) -> str:
    return f"v{v}-{STEPS[t]}-{KINDS[(v + t) % 5]}"


def right_rows(v: int) -> list[tuple[object, int]]:
    """The right table of Merge: one row per different non-blank key of the ORIGINAL rows, Weight = 10 x its position."""
    key = CHARTS[v][3]
    seen: list = []
    for row in base_rows(False):
        if row[key] is not None and row[key] not in seen:
            seen.append(row[key])
    return [(value, 10 * (i + 1)) for i, value in enumerate(seen)]


def step_rows(v: int, t: int, changed: bool) -> tuple[list[dict], str | None, str]:
    """(rows after the step, category column, value column) of one path."""
    _, category, value, key = CHARTS[v]
    rows = base_rows(changed)
    step = STEPS[t]
    if step == "type":
        column, kind = CHANGE[v]
        for row in rows:
            cell = row[column]
            if kind == "Decimal Number" and cell is not None:
                row[column] = float(cell)
            elif kind == "Whole Number" and column == "Flag" and cell is not None:
                row[column] = 1 if cell else 0
            elif kind == "Whole Number" and column == "Bad":
                row[column] = cell if isinstance(cell, int) else None  # an error cell is a blank in the model
            elif kind == "Text" and cell is not None:
                row[column] = str(cell)
            elif kind == "Date/Time" and cell is not None:
                row[column] = dt.datetime(cell.year, cell.month, cell.day)
            elif kind == "Date" and cell is not None:
                row[column] = cell.date()
        if v == 5:
            value = "Bad"
    elif step == "replace":
        column, find, put = REPLACE[v]
        old, new = _value(column, find), _value(column, put)
        for row in rows:
            if row[column] == old:
                row[column] = new
    elif step == "group":
        by = category or "City"
        groups: dict = {}
        for row in rows:
            groups.setdefault(row[by], []).append(row[value])
        rows = [{by: k, "Total": total(values)} for k, values in groups.items()]
        value = "Total"
    elif step == "append":
        rows = rows + _rows(APPENDED)
    elif step == "merge":
        weights = dict(right_rows(v))
        for row in rows:
            row["Weight"] = weights.get(row[key]) if row[key] is not None else None
        value = "Weight"
    return rows, category, value


def total(values: list):
    kept = [x for x in values if x is not None]
    return sum(kept) if kept else None


def expected_points(v: int, t: int, changed: bool) -> dict:
    """{category (None = blank): sum}; the card is {"card": sum}."""
    rows, category, value = step_rows(v, t, changed)
    if category is None:
        return {"card": total([r[value] for r in rows])}
    groups: dict = {}
    for row in rows:
        groups.setdefault(row[category], []).append(row[value])
    return {k: total(x) for k, x in groups.items()}


def expected_types(v: int, t: int) -> dict[str, str]:
    types = {"Num": "Whole number", "City": "Text", "Qty": "Whole number", "Price": "Decimal number", "Day": "Date",
             "At": "Date/Time", "Flag": "True/False", "Bad": "Text"}
    step = STEPS[t]
    if step == "type":
        column, kind = CHANGE[v]
        types[column] = {"Decimal Number": "Decimal number", "Whole Number": "Whole number"}.get(kind, kind)
    elif step == "group":
        by = CHARTS[v][1] or "City"
        types = {by: types[by], "Total": types[CHARTS[v][2]]}
    elif step == "merge":
        types["Weight"] = "Whole number"
    return types


# ------------------------------------------------------------------------------------------------------- the files
def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return str(value)


def _write_csv(path: Path, names: list[str], rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(names)
        writer.writerows([[_text(r[c]) for c in names] for r in rows])


def write_file(target: Path, kind: str, names: list[str], rows: list[dict]) -> None:
    if kind == "csv":
        _write_csv(target, names, rows)
    elif kind == "xlsx":
        import openpyxl
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.title = "Data"
        sheet.append(names)
        for row in rows:
            sheet.append([row[c] for c in names])
        book.save(target)
    elif kind == "json":
        records = [{c: (r[c].isoformat() if isinstance(r[c], (dt.date, dt.datetime)) else r[c]) for c in names} for r in rows]
        target.write_text(json.dumps(records), encoding="utf-8")
    elif kind == "xml":
        body = "".join("<row>" + "".join(f"<{c}>{_text(r[c])}</{c}>" for c in names if r[c] is not None) + "</row>" for r in rows)
        target.write_text(f"<rows>{body}</rows>", encoding="utf-8")
    else:
        target.mkdir(exist_ok=True)
        _write_csv(target / "part1.csv", names, rows[:7])
        _write_csv(target / "part2.csv", names, rows[7:])


def suffix(kind: str) -> str:
    return "" if kind == "folder" else "." + kind


# ------------------------------------------------------------------------------------------------------- the driving
class CannotAsk(Exception):
    pass


def _load_app():
    from daily import ui
    from journeys import common
    return ui, common


def open_source(d, path: Path, kind: str) -> None:
    ui, common = _load_app()
    d.click("name=ribbonCommandPrimary_data.openPicker")
    d.files(path)
    source = {"csv": "Text/CSV", "xlsx": "Excel Workbook", "json": "JSON", "xml": "XML", "folder": "Folder"}[kind]
    d.wait("visible", f"name=getDataSource_{source}")
    d.click(f"name=getDataSource_{source}")
    d.click("name=getDataConnectButton")
    d.wait("idle", timeout=60)
    if kind == "folder":
        d.click("text=Preview combined data")
        d.wait("idle", timeout=60)
        d.click("window=Combine files from folder text=Load")
        d.wait("idle", timeout=60)
    text = common.text_of(d)
    if "navigatorTree" in text and kind == "xlsx":
        d.click(f"name=navigatorTree item={path.name} [1]/Data part=check")
        d.wait("idle")
    if "navigatorLoadButton" in common.text_of(d):
        d.click("name=navigatorLoadButton")
        d.wait("idle", timeout=60)
    if "powerQueryCloseApplyButton" in common.text_of(d):
        from daily.j_clean import apply_close
        apply_close(d)
    if 'window "Import data"' in common.text_of(d):
        refusal = re.findall(r'QLabel\S* "([^"]*(?:XML|JSON|record|column)[^"]*)"', common.text_of(d))
        raise AssertionError(f"the {kind} file is refused at import: {refusal[-1:]}")


def table_names(d) -> list[str]:
    ui, common = _load_app()
    ui.goto(d, "Report")
    return list(dict.fromkeys(re.findall(r"#fieldTable_(.+?)(?: \"[^\"]*\")? @", common.text_of(d))))


def hunter(d):
    from pq_ribbon_hunt import Hunt
    from studio_drive import DriveError
    ui, common = _load_app()
    hunt = Hunt.__new__(Hunt)
    hunt.d, hunt.common, hunt.DriveError = d, common, DriveError
    return hunt


def open_editor(d, query: str) -> None:
    ui, common = _load_app()
    ui.goto(d, "Data")
    common.click_named(d, "ribbonTab_Home")
    d.click("name=ribbonCommand_data.transform")
    d.wait("visible", "name=powerQueryCloseApplyButton", timeout=60)
    d.resize(2400, 900, target="name=powerQueryEditorDialog")
    d.wait("idle")
    if "powerQueryQueriesList" in common.text_of(d):
        d.click(f"name=powerQueryQueriesList item={query}")
        d.wait("idle")


def do_step(d, v: int, t: int, query: str) -> str:
    """Do the step of one path; returns the table the chart reads."""
    ui, common = _load_app()
    from daily.j_clean import apply_close, menu, operation_ok, select_first
    from daily.ui import combo_pick
    step = STEPS[t]
    if step == "none":
        return query
    open_editor(d, query)
    hunt = hunter(d)
    if step == "type":
        column, kind = CHANGE[v]
        hunt.select_columns([column])
        hunt.route("Home", f"Data Type: Any > {kind}", cols=[column])
        for button in ("Replace current", "Replace Current"):
            if button in common.text_of(d):
                d.click(f"text={button}")
                d.wait("idle")
    elif step == "replace":
        column, find, put = REPLACE[v]
        hunt.select_columns([column])
        hunt.route("Home", "Replace Values", fields={"replaceValuesFind": find, "replaceValuesWith": put}, cols=[column])
    elif step == "group":
        by = CHARTS[v][1] or "City"
        common.click_tab(d, "Home")
        select_first(d)
        d.click("name=powerQueryCommand_group_by")
        d.wait("visible", "name=groupByOkButton", timeout=30)
        combo_pick(d, "groupByColumnCombo_0", by)
        d.type("name=groupByNewName_0", "Total", clear=True)
        combo_pick(d, "groupByOperation_0", "Sum")
        combo_pick(d, "groupByAggColumn_0", CHARTS[v][2])
        d.click("name=groupByOkButton")
        d.wait("gone", "name=groupByOkButton", timeout=30)
        d.wait("idle")
    else:
        common.click_tab(d, "Home")
        if step == "append":
            hunt.route("Home", "Append Queries")
        else:
            merge_queries(d, CHARTS[v][3])
        query = "Append query" if step == "append" else "Merge query"
    if "powerQueryCloseApplyButton" in common.text_of(d):
        apply_close(d)
    return query


def merge_queries(d, key: str) -> None:
    """Left outer on `key`: both key combos are set by hand (a folder gives both sides Source.Name, the first common name)."""
    from daily.ui import combo_pick
    d.click("name=powerQueryMergeQueriesButton")
    d.wait("visible", "text=Create query", timeout=30)
    for index in (3, 4):  # left table, right table, join kind, left key, right key
        combo_pick(d, f"window=Merge queries class=QComboBox index={index}", key)
    d.click("class=QPushButton text=Create query")
    d.wait("gone", "text=Create query", timeout=30)
    d.wait("idle")


def build_chart(d, v: int, t: int, table: str) -> None:
    ui, common = _load_app()
    vtype, category, _, _ = CHARTS[v]
    _, _, value = step_rows(v, t, False)
    if STEPS[t] == "merge":
        value = "Right.Weight"
    ui.goto(d, "Report")
    if len(table_names(d)) > 1:
        ui.pane_table(d, table)
    if STEPS[t] == "merge":
        ui.ensure_field(d, table, "Num")
        names = re.findall(r"#reportFieldName_(\S*Weight)", common.text_of(d))
        if not names:
            raise AssertionError("no Weight column in the merged table")
        value = names[0]
    if vtype == "card":
        ui.add_visual(d, "card", {"Fields": value}, table)
    else:
        ui.add_visual(d, vtype, {"X_axis": category, "Y_axis": value}, table)


def category_of(text: str, category: str):
    """A label of the Show as table rows as a plain value; a date keeps its day (and time), a year stays a year."""
    if text in ("(Blank)", ""):
        return None
    if category == "City":
        return text
    if category == "Flag":
        return {"true": True, "false": False, "1": 1, "0": 0, "1.0": 1, "0.0": 0}.get(text.lower(), text)
    if category == "Qty":
        try:
            return float(text.replace(",", ""))
        except ValueError:
            return text
    for form in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%m/%d/%Y", "%m/%d/%Y %I:%M:%S %p",
                 "%d %B %Y", "%B %d, %Y", "%d-%b-%y"):
        try:
            return dt.datetime.strptime(text, form)
        except ValueError:
            continue
    return text


def normal_expected(points: dict, category: str | None, level: str) -> dict:
    out: dict = {}
    for key, value in points.items():
        if isinstance(key, dt.date) and level == "month":
            key = key.strftime("%b")
        elif isinstance(key, dt.date) and level == "year":
            key = str(key.year)
        elif isinstance(key, dt.datetime):
            pass
        elif isinstance(key, dt.date):
            key = dt.datetime(key.year, key.month, key.day)
        elif category == "Qty" and key is not None:
            key = float(key)
        out.setdefault(key, []).append(value)
    return {k: total(x) for k, x in out.items()}


def number(text: str):
    if text in ("", "(Blank)"):
        return None
    return float(text.replace(",", "").replace("$", ""))


def read_chart(d, v: int, kind: str) -> tuple[dict, str, str]:
    """(points, date level, bad label): an empty label of a blank category is reported, not raised, so the values are compared."""
    ui, common = _load_app()
    vtype, category, _, _ = CHARTS[v]
    ui.goto(d, "Report")
    d.wait("idle")
    if vtype == "card":
        cards = ui.card_texts(d)
        if not cards:
            raise AssertionError("no card value on the page")
        return {"card": number(cards[0])}, "day", ""
    if "visualHeader_more" not in common.text_of(d):
        d.click(f"name=chartCard_{'Bar' if vtype == 'bar' else 'Column' if vtype == 'column' else 'Line'} chart")
        d.wait("idle")
    rows = ui.chart_table(d)
    ui.chart_back(d)
    # an empty text is not in the snapshot: a row of one number is the empty (text) category, one other text is a blank value
    rows = [r if len(r) == 2 else (["", r[0]] if re.fullmatch(r"-?[\d,]+(\.\d+)?", r[0]) else [r[0], ""]) for r in rows]
    labels = [r[0] for r in rows]
    bad_label = ""
    if "" in labels and not (category == "City" and kind in ("csv", "folder")):  # an empty TEXT cell stays a blank label
        bad_label = f"a blank category must read (Blank): {rows}"
    level = "day"
    if category in ("Day", "At") and labels:  # UX2.2: a date axis shows years, or months inside one year
        if all(re.fullmatch(r"\d{4}|\(Blank\)", x) for x in labels if x):
            level = "year"
        elif all(re.fullmatch(r"Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec|\(Blank\)", x) for x in labels if x):
            level = "month"
    out: dict = {}
    for row in rows:
        key = category_of(row[0], category) if level == "day" else (None if row[0] in ("(Blank)", "") else row[0])
        if key in out:
            raise AssertionError(f"two points called {row[0]!r}: {rows}")
        out[key] = number(row[1])
    return out, level, bad_label


def same(got: dict, want: dict) -> bool:
    # a chart hides a category whose value is blank (the value query drops blank rows); a blank point, if drawn, is as good
    got = {k: v for k, v in got.items() if v is not None}
    want = {k: v for k, v in want.items() if v is not None}
    if set(got) != set(want):
        return False
    for key, value in want.items():
        other = got[key]
        if (value is None) != (other is None):
            return False
        if value is not None and abs(value - other) > 0.006:
            return False
    return True


def check_points(d, v: int, t: int, changed: bool) -> str:
    """Asserts the values; returns the bad-label text ("" if none) for the caller to assert after its other checks."""
    got, level, bad_label = read_chart(d, v, KINDS[(v + t) % 5])
    want = normal_expected(expected_points(v, t, changed), CHARTS[v][1], level)
    assert same(got, want), f"chart {got} != {want} (level {level})"
    return bad_label


def check_types(d, v: int, t: int, table: str) -> None:
    ui, common = _load_app()
    view = ui.data_view(d, table)
    got = view.types()
    want = expected_types(v, t)
    want.pop("Total", None)  # CANNOT-ASK: no saved Power BI answer gives the type of a Group By total (NEEDS-PBI-CHECK)
    bad = {}
    for name, kind in want.items():
        key = name if name in got else next((n for n in got if n.endswith("." + name)), name)
        if str(got.get(key)).lower() != kind.lower():
            bad[name] = (got.get(key), kind)
    assert not bad, f"model types (got, want) {bad}"


def run_path(v: int, t: int, work: Path) -> dict[str, tuple[str, str]]:
    """{stage: (PASS | FAIL | CANNOT-ASK, why)} of one path, all three stages in one app session."""
    from studio_drive import StudioDriver
    ui, common = _load_app()
    kind = KINDS[(v + t) % 5]
    out = {stage: ("CANNOT-ASK", "not reached") for stage in STAGES}
    main_path = work / f"main{suffix(kind)}"
    write_file(main_path, kind, COLUMNS, base_rows(False))
    project = work / "report.npa"
    stage = "C"
    d = StudioDriver(out=work / "_app", session=work / "_app" / "session.json")
    (work / "_app").mkdir(exist_ok=True)
    d.start()
    try:
        d.resize(1700, 950)
        open_source(d, main_path, kind)
        first = table_names(d)[0]
        table = first
        if STEPS[t] in ("append", "merge"):
            other = work / f"other{suffix(kind)}"
            if STEPS[t] == "append":
                write_file(other, kind, COLUMNS, _rows(APPENDED))
            else:
                key = CHARTS[v][3]
                write_file(other, kind, [key, "Weight"], [{key: k, "Weight": w} for k, w in right_rows(v)])
            open_source(d, other, kind)
        table = do_step(d, v, t, first)
        build_chart(d, v, t, table)
        try:
            bad_label = check_points(d, v, t, False)
            assert not bad_label, bad_label
            out["C"] = ("PASS", "")
        except AssertionError as exc:
            out["C"] = ("FAIL", str(exc)[:400])

        stage = "O"
        from daily.j_user import file_save_as
        file_save_as(d, project)
        assert project.exists(), "the project file was not written"
        common.click_named(d, "ribbonTab_File")
        d.click("name=ribbonCommand_project.new")
        d.wait("idle", timeout=30)
        assert not table_names(d), "File > New left fields in the list"
        common.click_named(d, "ribbonTab_File")
        d.files(project)
        d.click("name=ribbonCommand_project.open")
        d.wait("idle", timeout=60)
        try:
            bad_label = check_points(d, v, t, False)
            check_types(d, v, t, table)
            assert not bad_label, bad_label
            out["O"] = ("PASS", "")
        except AssertionError as exc:
            out["O"] = ("FAIL", str(exc)[:400])

        stage = "R"
        write_file(main_path, kind, COLUMNS, base_rows(True))
        ui.goto(d, "Report")
        common.click_named(d, "ribbonTab_Home")
        d.click("name=ribbonCommand_data.refresh")
        d.wait("idle", timeout=60)
        try:
            bad_label = check_points(d, v, t, True)
            assert not bad_label, bad_label
            out["R"] = ("PASS", "")
        except AssertionError as exc:
            out["R"] = ("FAIL", str(exc)[:400])
    except Exception as exc:  # noqa: BLE001 - a driver or app failure ends the path; the later stages are not reached
        import traceback
        where = " <- ".join(f"{f.name}:{f.lineno}" for f in reversed(traceback.extract_tb(exc.__traceback__)[-4:]))
        out[stage] = ("FAIL", f"{type(exc).__name__}: {str(exc)[:500]} [{where}]")
        try:
            d.shot(work / f"fail_{stage}.png")
        except Exception:  # noqa: BLE001
            pass
    finally:
        try:
            d.stop()
        except Exception:  # noqa: BLE001
            pass
    return out


def _work(pid: str) -> Path:
    base = Path(os.environ.get("UX26_A1_WORK") or tempfile.mkdtemp(prefix="ux26a1_"))
    work = base / pid
    import shutil
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    return work


# OI-676: an XML record that leaves an element out is refused at import (needs file_import, track B). Power BI fills
# null there: tests/pq_xml_tables_answers.json a01_mixed_sibling_names_T.
OPEN: dict[tuple[str, str], str] = {(path_id(v, t), stage): "OI-676" for v, t in PATHS if (v + t) % 5 == 3 for stage in STAGES}
# OI-677: the line chart itself shows "(Blank)" for a blank Date/time category; only its "Show as table" rows give an empty
# label (needs controller._BLANK_CELL_TYPES).
OPEN.update({("v4-none-folder", stage): "OI-677" for stage in STAGES})
KNOWN_TEXT = {"OI-676": "different ordered field structure", "OI-677": "must read (Blank)"}  # what `why` must say


def for_known_reason(out: dict[str, tuple[str, str]], stage: str, row: str) -> bool:
    text = KNOWN_TEXT[row]
    if text in out[stage][1]:
        return True
    # a refused import ends the path: the later stages are not reached, and stage C says why
    return row == "OI-676" and out[stage] == ("CANNOT-ASK", "not reached") and text in out["C"][1]


@pytest.mark.parametrize("v,t", PATHS, ids=[path_id(v, t) for v, t in PATHS])
def test_path(v: int, t: int) -> None:
    pid = path_id(v, t)
    out = run_path(v, t, _work(pid))
    print(json.dumps({pid: out}))
    failing = {s for s in STAGES if out[s][0] != "PASS"}
    known = {s for s in STAGES if (pid, s) in OPEN}
    assert failing == known, f"{pid}: failing {sorted(failing)} known {sorted(known)}: " + json.dumps(out)
    other = sorted(s for s in known if not for_known_reason(out, s, OPEN[(pid, s)]))
    assert not other, f"{pid}: {other} failed for another reason than the known one: " + json.dumps(out)


if __name__ == "__main__":
    from concurrent.futures import ProcessPoolExecutor
    wanted = sys.argv[1:]
    chosen = [(v, t) for v, t in PATHS if not wanted or any(w in path_id(v, t) for w in wanted)]
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    with ProcessPoolExecutor(int(os.environ.get("UX26_A1_JOBS", "6"))) as pool:
        jobs = {path_id(v, t): pool.submit(run_path, v, t, _work(path_id(v, t))) for v, t in chosen}
        counts: dict[str, dict[str, int]] = {s: {"PASS": 0, "FAIL": 0, "CANNOT-ASK": 0} for s in STAGES}
        for pid, job in jobs.items():
            out = job.result(timeout=600)
            for stage, (status, why) in out.items():
                counts[stage][status] += 1
                if status != "PASS":
                    print(f"{pid} {stage} {status}: {why}", flush=True)
    for stage, row in counts.items():
        print(stage, row)
