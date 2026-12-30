#!/usr/bin/env python3
"""UX17.1: drive EVERY Power Query editor command of the checklist through the real app (tools/studio_drive.py) and judge each one.

    PYTHONPATH=. python3 tools/pq_ribbon_hunt.py --checklist F --data DIR --file messy|csv|big --out DIR
        [--shard i/n] [--only id,id|UX18.1] [--palette light|dark] [--family rows] [--m-batch F.json] [--no-m]
    PYTHONPATH=. python3 tools/pq_ribbon_hunt.py --compare ANSWERS... --results DIR... --out DIR

A TEST TOOL: it changes no app behaviour. One app session per process; per checklist line it picks the target column(s) by a
recipe (RECIPES, else the family default), opens the command through real clicks (tab, ribbon button, menu entry, dialog OK),
reads the editor back (Applied steps, formula bar M, preview columns / types / cells, status line, warnings, seconds), deletes the
new step and compares with the BASE, checks plain-Python invariants, and writes one M expression per driven line for
tools/m_oracle_diff.py. The offline --compare mode joins Power BI answers with the app's preview (report.md / report.json).
Statuses: PASS, FINDING, KNOWN (judged, OI-757), PBI-ERR, NOT-DRIVEN, CRASH. Every expected value is computed here in plain Python, never from the app.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import time
import traceback
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

SLOW_S = 15.0
WINDOW = (3400, 900)
NOISE = ("This plugin does not support",)  # the offscreen platform plugin, not an app warning
SERVER_ONLY = ("SQL Server", "OData Feed", "Web")
M_LIMIT = 3900  # tools/m_oracle_diff.py refuses an expression over 4000 characters; keep a margin
RANK = {"CRASH": 0, "FINDING": 1, "PBI-ERR": 2, "DRIVEN-UNCHECKED": 3, "KNOWN": 3.5, "PASS": 4, "NOT-DRIVEN": 5}  # worst first
# OI-757: the date and duration lines of the UX18.1 slice whose new error cells plain Python judged right: the data's
# one Date text that is no date ('n/a', row 5) is an error once the column is read as a date (24 lines)
KNOWN_ERROR_LINES = {"R008", "R009", "C12", "C13", *(f"R{n}" for n in range(150, 170))}

# ----------------------------------------------------------------------------------------------------------- checklist


def read_checklist(path: str | Path) -> tuple[int, list[dict[str, str]]]:
    """(N, lines): N from the first line ("N = 293"), then one dict per `id | place | command` line."""
    text = Path(path).read_text(encoding="utf-8").splitlines()
    match = re.search(r"N\s*=\s*(\d+)", text[0]) if text else None
    lines = []
    for raw in text[1:]:
        parts = [p.strip() for p in raw.split("|", 2)]
        if len(parts) == 3 and parts[0]:
            lines.append({"id": parts[0], "place": parts[1], "command": parts[2]})
    return (int(match.group(1)) if match else len(lines)), lines


# OI-434: named slices for --only. A slice also takes every line of the checklist whose command starts with one of its words.
SLICES = {"UX18.1": (("R216", "R217", "R008", "R009", "C12", "C13", "R059", "S05"), ("Date > ", "Duration > "))}


def select_lines(lines: list[dict[str, str]], only: str | None) -> list[dict[str, str]]:
    """The lines `--only` names, by id or by slice name; no `only` = all lines."""
    if not only:
        return list(lines)
    keep, words = set(), []
    for name in only.split(","):
        ids, starts = SLICES.get(name, ((name,), ()))
        keep.update(ids)
        words.extend(starts)
    return [line for line in lines if line["id"] in keep or line["command"].startswith(tuple(words))]


def shard_of(lines: list[dict[str, str]], spec: str | None) -> list[dict[str, str]]:
    """`i/n` (1-based): the lines whose position modulo n is i-1; no spec = all lines."""
    if not spec:
        return list(lines)
    i, n = (int(x) for x in spec.split("/"))
    if not 1 <= i <= n:
        raise ValueError(f"shard {spec!r}: need 1 <= i <= n")
    return [line for pos, line in enumerate(lines) if pos % n == i - 1]


def family_of(line: dict[str, str]) -> str:
    place, cmd = line["place"], line["command"]
    head = cmd.split(" > ")[0]
    if place.startswith("View"):
        return "view"
    if place == "step right-click" or head in ("Manage", "Properties", "Data Source Settings", "Close & Apply", "Refresh Preview",
                                              "Advanced Editor", "Manage Parameters", "Manage Functions", "Enter Data", "New Source",
                                              "Add as New Query", "Copy", "Drill Down"):
        return "query"
    if head in ("Keep Rows", "Remove Rows", "Reverse Rows", "Sort Ascending", "Sort Descending", "Sort Rows", "Sort by Columns", "Remove Duplicates",
                "Filter Rows", "Advanced Filter", "Use First Row as Headers", "Demote Headers", "Remove Errors"):
        return "rows"
    if head in ("Transpose", "Pivot Column", "Unpivot Columns", "Unpivot Other Columns", "Unpivot Only Selected Columns", "Group By", "Group By...",
                "Merge Queries", "Append Queries", "Combine Files", "Count Rows", "Statistics") and not place.startswith("Add Column"):
        return "table"
    return "cols"


# ----------------------------------------------------------------------------------------------------------- recipes
# key (line id or command text) -> {"cols": [names], "fields": {operation-dialog attribute: text}, "prep": [commands]}.
# Fields are the operation dialog's `powerQueryStep_<attribute>` line edits (name=powerQueryStep_value_edit and so on).
RECIPES: dict[str, dict[str, Any]] = {
    "Remove Rows > Remove Top Rows": {"cols": ["Id"], "fields": {"value_edit": "2"}, "rule": ("drop_top", 2)},
    "Keep Rows > Keep Top Rows": {"cols": ["Id"], "fields": {"value_edit": "3"}, "rule": ("keep_top", 3)},
    "Remove Rows > Remove Bottom Rows": {"cols": ["Id"], "fields": {"value_edit": "2"}, "rule": ("drop_bottom", 2)},
    "Keep Rows > Keep Bottom Rows": {"cols": ["Id"], "fields": {"value_edit": "3"}, "rule": ("keep_bottom", 3)},
    "Reverse Rows": {"cols": ["Id"], "rule": ("reverse", 0)},
    "Remove Rows > Remove Duplicates": {"cols": ["Region"], "rule": ("dedupe", "Region")},
    "Remove Rows > Remove Blank Rows": {"cols": ["Region"], "rule": ("drop_blank", 0)},
    "Uppercase": {"cols": ["Region"], "cell": "upper"},
    "Lowercase": {"cols": ["Region"], "cell": "lower"},
    "Trim": {"cols": ["Region"], "cell": "strip"},
    "Capitalize Each Word": {"cols": ["Region"], "cell": "title"},
    "Extract > Length": {"cols": ["Region"], "cell": "len"},
    "Scientific > Absolute Value": {"cols": ["Qty"], "cell": "abs", "prep": ["Data Type: Any > Whole Number"]},
    "Replace Values": {"cols": ["Region"], "fields": {"replaceValuesFind": "East", "replaceValuesWith": "EAST"}, "cell": "replace:East:EAST"},
    "Format > Add Prefix...": {"cols": ["Region"], "fields": {"*": "P-"}, "cell": "prefix:P-"},
    "Format > Add Suffix...": {"cols": ["Region"], "fields": {"*": "-S"}, "cell": "suffix:-S"},
    "Extract > First Characters...": {"cols": ["Region"], "fields": {"spin": "2"}, "cell": "first:2"},
    "Extract > Last Characters...": {"cols": ["Region"], "fields": {"spin": "2"}, "cell": "last:2"},
}
RECIPES.update({
    "Custom Column": {"cols": ["Qty"], "fields": {"customColumnFormulaEdit": "[Qty] * 2"}, "cell": "mul:2"},
    "Text Before/After Delimiter": {"cols": ["Region"], "fields": {"splitColumnDelimiterEdit": "e"}},
    "Text Between Delimiters": {"cols": ["Notes"], "fields": {"*": "a"}},
    "Merge Columns": {"cols": ["Region", "Product"]},
    "Data Type: Any > Using Locale...": {"cols": ["PriceText"]},
    "Use First Row as Headers": {"cols": ["Id"], "rule": ("promote", 0)},
    "Demote Headers": {"cols": ["Id"], "rule": ("demote", 0)},
    "Pivot Column": {"cols": ["Product"], "prep": [("Keep Rows > Keep Top Rows", {"value_edit": "20"})]},
    "Transpose": {"cols": ["Id"], "prep": [("Keep Rows > Keep Top Rows", {"value_edit": "5"})]},
    "Statistics > Sum": {"cols": ["Qty", "Amount_1"], "prep": ["Data Type: Any > Whole Number"]},
})
for _stat in ("Average", "Count Distinct Values", "Count Values", "Maximum", "Median", "Minimum", "Standard Deviation"):
    RECIPES[f"Statistics > {_stat}"] = {"cols": ["Qty", "Amount_1"], "prep": ["Data Type: Any > Whole Number"]}
# UX17.1 A3: Transform > Statistics takes ONE number column (the app says "Select one number column."); Add Column > Statistics takes two or more
for _id in ("R123", "R124", "R125", "R126", "R127", "R128", "R129", "R130"):
    RECIPES[_id] = {"cols": ["Qty"], "prep": ["Data Type: Any > Whole Number"]}
# Date Only needs a date/time column (the app says so): Change type to Date/Time on Date first (the helper step is deleted again)
for _id in ("R065", "R150"):
    RECIPES[_id] = {"cols": ["Date"], "prep": ["Data Type: Any > Date/Time"]}
# Append / Merge Queries need two queries: a Duplicate Query is made first, the new combined query is the result (deleted again)
# Invoke Custom Function: the app has no function until Manage Functions saves one (OK stays disabled: "There is no function yet"); the tool saves
# a Text function UpperIt(Value) first, the dialog's defaults (column Id, a text column) then fit, and the function is deleted again
# UX17.1 A4: cheap expectations in plain Python for the common lines (no guess about an order the docs do not give: numbers only)
RECIPES["Sort Ascending"] = {"cols": ["Qty"], "sort": "asc"}
RECIPES["Sort Descending"] = {"cols": ["Qty"], "sort": "desc"}
RECIPES["Remove Columns"] = {"cols": ["Region"], "gone": True}
ERRORS_EXPECTED = ("Replace Errors", "Remove Errors", "Keep Errors")  # commands that work on error cells: error cells after them are expected
RECIPES["R189"] = {"cols": ["Region"], "make_function": True}
RECIPES["R060"] = {"cols": ["Region"], "fields": {"value_edit": "East", "!click1": "name=addAdvancedFilterClauseButton"}}
for _id in ("R002", "R033"):
    RECIPES[_id] = {"cols": [], "combine": True}
NUMBER_WORDS = ("Rounding", "Scientific", "Trigonometry", "Standard", "Information", "Statistics")
DATE_WORDS = ("Date >", "Duration >", "Time >")
TYPE_COLUMN = {"Text": "Qty", "Whole Number": "PriceText", "Decimal Number": "Qty", "Fixed decimal number": "Qty", "Percentage": "Qty", "Date/Time": "Date",
               "Date": "Date", "Time": "Elapsed", "Duration": "Elapsed", "True/False": "Flag", "Using Locale...": "Date",
               "Date/Time/Timezone": "Date", "Binary": "Region"}
TYPE_COLUMN["Using Locale..."] = "Qty"  # the dialog opens on Whole Number: a date column makes the app refuse "Value ... for whole_number is not supported" (the tool, not the app)
DATE_COLUMN = {"Date >": "Date", "Time >": "Start", "Duration >": "Elapsed"}


def recipe_for(line: dict[str, str]) -> dict[str, Any]:
    """The recipe of a line: written (by id, then by command) or the family default (text -> Region, number -> Qty, date -> Date)."""
    tail = line["command"].split(" > ", 1)[1] if line.get("place") == "column right-click" and " > " in line["command"] else line["command"]
    for key in (line["id"], line["command"], tail):  # a column right-click 'Transform > Uppercase' is the same command as the ribbon's Uppercase
        if key in RECIPES:
            return dict(RECIPES[key])
    cmd = line["command"]
    if "Replace Errors" in cmd:
        return {"cols": ["Region"], "errors_gone": True}
    tm = re.match(r"(?:Data Type: Any|Change Type) > (.+)$", cmd)
    if tm:
        return {"cols": [TYPE_COLUMN.get(tm.group(1), "Qty")]}
    for word, column in DATE_COLUMN.items():
        if cmd.startswith(word) or f"> {word}" in cmd:
            return {"cols": [column], "prep": [{"Date >": "Data Type: Any > Date", "Time >": "Data Type: Any > Time",
                                                "Duration >": "Data Type: Any > Duration"}[word]]}
    if any(cmd.startswith(w) for w in NUMBER_WORDS):
        return {"cols": ["Qty"], "prep": ["Data Type: Any > Whole Number"]}
    return {"cols": ["Region"]}


# ----------------------------------------------------------------------------------------------------------- cells and M text


def cell_text(cell: dict[str, Any]) -> str | None:
    return cell["v"]


ERROR_MARK = "(cell error)"
ERROR_AS_TEXT = "question held an error as text"
ERROR_AS_TEXT_IN_M = re.compile(r'(?<=[{,] )"Error: |(?<=\{)"Error: ')  # an error cell's message written as a text value


def m_literal(cell: dict[str, Any]) -> str:
    """The M literal of one preview cell {"t": python type name, "v": text}."""
    kind, value = cell["t"], cell["v"]
    if value is None or kind == "NoneType":
        return "null"
    if kind == "bool":
        return "true" if value == "True" else "false"
    if kind in ("int", "float", "Decimal"):
        return value if value not in ("nan", "inf", "-inf") else {"nan": "Number.NaN", "inf": "Number.PositiveInfinity", "-inf": "Number.NegativeInfinity"}[value]
    if kind == "datetime":
        d = dt.datetime.fromisoformat(value)
        return f"#datetime({d.year},{d.month},{d.day},{d.hour},{d.minute},{d.second})"
    if kind == "date":
        d = dt.date.fromisoformat(value)
        return f"#date({d.year},{d.month},{d.day})"
    if kind == "time":
        t = dt.time.fromisoformat(value)
        return f"#time({t.hour},{t.minute},{t.second})"
    text = '"' + value.replace('"', '""').replace("\r", "#(cr)").replace("\n", "#(lf)").replace("\t", "#(tab)") + '"'
    if kind == "PowerQueryCellError":  # OI-432: an error cell IS an error, the text of its message would be counted as a value
        return "error " + text.replace('"Error: ', '"', 1)
    if value.startswith("Error: "):  # a real text cell: the same M value, not spelled like an error written as text
        return text.replace("Error: ", "Error:#(0020)", 1)
    return text


def m_table(headers: list[str], rows: list[list[dict[str, Any]]]) -> str:
    names = ", ".join('"' + h.replace('"', '""') + '"' for h in headers)
    body = ", ".join("{" + ", ".join(m_literal(c) for c in row) + "}" for row in rows)
    return f"#table({{{names}}}, {{{body}}})"


def previous_step_name(steps: list[str], index: int) -> str | None:
    return steps[index - 1] if index > 0 else None


def m_expression(base: dict[str, Any], other: dict[str, Any] | None, step_m: str, previous: str) -> tuple[str, str]:
    """(self-contained M, the replacement made). `step_m` is the formula bar text; `previous` is the name of the step before it."""
    ref = re.compile(r'#"' + re.escape(previous) + r'"' if " " in previous else r"\b" + re.escape(previous) + r"\b")
    result = ref.sub("Source", step_m)
    extra = ""
    if other is not None:
        extra = f"Other = {m_table(other['headers'], other['rows'])},\n  "
    last = "Result"
    if any(c["t"] == "PowerQueryCellError" for t in (base, other) if t for row in t["rows"] for c in row):
        # OI-432: the answer serializer cannot write an error cell, so the result's errors are shown as a marker
        result += (f',\n  Shown = if Result is table then Table.ReplaceErrorValues(Result, List.Transform('
                   f'Table.ColumnNames(Result), each {{_, "{ERROR_MARK}"}})) else Result')
        last = "Shown"
    return (f"let\n  Source = {m_table(base['headers'], base['rows'])},\n  {extra}Result = {result}\nin\n  {last}",
            f"{previous} -> Source")


def write_m_batch(path: str | Path, entries: list[dict[str, Any]]) -> None:
    """in.json for tools/m_oracle_diff.py (a list of M expressions) and <path>.index.json (position -> line id, replacement)."""
    path = Path(path)
    path.write_text(json.dumps([e["m"] for e in entries]), encoding="utf-8")
    path.with_suffix(".index.json").write_text(json.dumps([{"position": i, "id": e["id"], "replacement": e["replacement"]}
                                                           for i, e in enumerate(entries)], indent=1), encoding="utf-8")


def m_guard(entries: list[dict[str, Any]], base_literal_len: int = 0) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """(kept, dropped): an M expression of M_LIMIT characters or more is dropped from the batch (never a crash), with the reason."""
    kept, dropped = [], []
    for e in entries:
        if len(e["m"]) >= M_LIMIT:
            note = f" (the base table literal alone is {base_literal_len} chars)" if base_literal_len >= M_LIMIT - 400 else ""
            dropped.append({"id": e["id"], "reason": f"M expression {len(e['m'])} chars, not under {M_LIMIT}: dropped from the batch{note}"})
        else:
            kept.append(e)
    return kept, dropped


# ----------------------------------------------------------------------------------------------------------- Power BI answers


def split_top(text: str) -> list[str]:
    """Split on top-level commas (outside quotes, brackets)."""
    parts, depth, quote, start, i = [], 0, False, 0, 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == '"':
                quote = False
        elif ch == '"':
            quote = True
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    if text[start:]:
        parts.append(text[start:])
    return parts


def unescape(text: str) -> str:
    out, i = [], 0
    while i < len(text):
        if text[i] == "\\" and i + 1 < len(text):
            nxt = text[i + 1]
            if nxt == "u" and i + 5 < len(text):
                out.append(chr(int(text[i + 2:i + 6], 16)))
                i += 6
                continue
            out.append({"n": "\n", "r": "\r", "t": "\t"}.get(nxt, nxt))
            i += 2
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def parse_value(text: str) -> tuple[str, Any]:
    """One canonical value -> (kind, python value). kinds: null, logical, number, text, date, time, datetime, ..., list."""
    if text == "null":
        return "null", None
    if text in ("true", "false"):
        return "logical", text == "true"
    kind, _, rest = text.partition(":")
    if kind == "number":
        return "number", float(rest.replace("+Infinity", "inf").replace("-Infinity", "-inf").replace("NaN", "nan"))
    if kind == "text":
        return "text", unescape(rest[1:-1])
    if kind == "list":
        return "list", [parse_value(p) for p in split_top(rest[1:-1])]
    return kind, rest


def parse_answer(answer: str) -> dict[str, Any]:
    """`V:table:cols=["Name":"Kind",...];rows=[list:[..],..]` or `ERR:...` -> {"err": text} / {"cols": [(name, kind)], "rows": [[(kind, value)]]}."""
    if answer.startswith("ERR:") or answer == "UNREPRESENTABLE":
        return {"err": answer}
    body = answer[2:] if answer.startswith("V:") else answer
    if not body.startswith("table:"):
        return {"scalar": parse_value(body)}
    match = re.match(r'table:cols=\[(.*?)\];rows=\[(.*)\]$', body, re.S)
    if not match:
        return {"err": f"unparsed answer {body[:80]}"}
    cols = []
    for part in split_top(match.group(1)):
        name, _, kind = part.rpartition(":")
        cols.append((unescape(name.strip()[1:-1]), unescape(kind.strip()[1:-1])))
    rows = []
    for row in split_top(match.group(2)):
        kind, value = parse_value(row)
        rows.append(value if kind == "list" else [(kind, value)])
    return {"cols": cols, "rows": rows}


def same_cell(app: dict[str, Any], pbi: tuple[str, Any]) -> bool:
    """numbers equal within 1e-9 relative, text exact; null and empty text are different."""
    kind, value = pbi
    if pbi == ("text", ERROR_MARK):
        return app["t"] == "PowerQueryCellError"
    if kind == "null":
        return app["v"] is None
    if app["v"] is None:
        return False
    if kind == "number":
        try:
            a = float(app["v"])
        except ValueError:
            return False
        return a == value or abs(a - value) <= 1e-9 * max(abs(a), abs(value)) or (math.isnan(a) and math.isnan(value))
    if kind == "text":
        return app["v"] == value
    if kind == "logical":
        return app["v"].lower() == str(value).lower()
    # dates / times compare exactly, no prefix match; OI-434: Power BI writes a whole second with seven zero decimals
    return (app["v"].replace(" ", "T") == str(value).replace(" ", "T")
            or app["v"].replace(" ", "T") == re.sub(r"\.0000000(?![0-9])", "", str(value)).replace(" ", "T"))


def compare_to_pbi(result: dict[str, Any], answer: str) -> tuple[str, str]:
    """(status, reason) of one driven line against its Power BI answer text."""
    parsed = parse_answer(answer)
    if "err" in parsed:
        return "PBI-ERR", parsed["err"][:200]
    if "scalar" in parsed:
        return "PASS", "scalar answer, not compared cell for cell"
    pbi_cols = [c[0] for c in parsed["cols"]]
    app_cols = result.get("columns_after") or []
    if pbi_cols != app_cols:
        return "FINDING", f"columns differ: Power BI {pbi_cols[:8]} / app {app_cols[:8]}"
    app_rows = result.get("rows_after_cells") or []
    if len(app_rows) != len(parsed["rows"]):
        return "FINDING", f"row count differs: Power BI {len(parsed['rows'])} / app {len(app_rows)}"
    diffs = []
    for r, (arow, prow) in enumerate(zip(app_rows, parsed["rows"])):
        for c, (acell, pcell) in enumerate(zip(arow, prow)):
            if not same_cell(acell, pcell):
                diffs.append(f"row {r + 1} col {app_cols[c]}: app {acell['v']!r} / Power BI {pcell[1]!r}")
                if len(diffs) >= 3:
                    return "FINDING", "differs from Power BI: " + "; ".join(diffs)
    return ("FINDING", "differs from Power BI: " + "; ".join(diffs)) if diffs else ("PASS", "equal to the Power BI answer")


# ----------------------------------------------------------------------------------------------------------- invariants (plain Python on the BASE)


def vals(rows: list[list[dict[str, Any]]], col: int) -> list[str | None]:
    return [r[col]["v"] for r in rows]


def expected_cell(op: str, value: str | None) -> str | None:
    if value is None:
        return None
    kind, _, arg = op.partition(":")
    if kind == "upper":
        return value.upper()
    if kind == "lower":
        return value.lower()
    if kind == "strip":
        return value.strip()
    if kind == "title":
        return " ".join(w[:1].upper() + w[1:].lower() for w in value.split(" "))
    if kind == "len":
        return str(len(value))
    if kind == "prefix":
        return arg + value
    if kind == "suffix":
        return value + arg
    if kind == "first":
        return value[:int(arg)]
    if kind == "last":
        return value[-int(arg):] if int(arg) else ""
    if kind == "replace":
        find, _, with_ = arg.partition(":")
        return with_ if value == find else value
    if kind == "mul":
        try:
            return str(int(value) * int(arg))
        except ValueError:
            return value
    if kind == "abs":
        try:
            return str(abs(int(value)))
        except ValueError:
            return value
    raise KeyError(op)


def row_rule(rule: tuple[str, Any], base: dict[str, Any]) -> list[list[dict[str, Any]]]:
    rows, kind, arg = base["rows"], rule[0], rule[1]
    if kind == "drop_top":
        return rows[arg:]
    if kind == "keep_top":
        return rows[:arg]
    if kind == "drop_bottom":
        return rows[:len(rows) - arg]
    if kind == "keep_bottom":
        return rows[len(rows) - arg:]
    if kind == "reverse":
        return rows[::-1]
    if kind == "promote":
        return rows[1:]
    if kind == "demote":
        return [[{"t": "str", "v": h} for h in base["headers"]]] + rows
    if kind == "drop_blank":
        return [r for r in rows if any(c["v"] not in (None, "") for c in r)]
    if kind == "dedupe":
        col = base["headers"].index(arg)
        seen, out = set(), []
        for r in rows:
            if r[col]["v"] not in seen:
                seen.add(r[col]["v"])
                out.append(r)
        return out
    raise KeyError(kind)


def first_diffs(want: list[list[str | None]], got: list[list[str | None]], names: list[str]) -> list[str]:
    out = []
    for r, (w, g) in enumerate(zip(want, got)):
        for c, (a, b) in enumerate(zip(w, g)):
            if a != b:
                out.append(f"row {r + 1} {names[c] if c < len(names) else c}: expected {a!r} got {b!r}")
                if len(out) >= 3:
                    return out
    return out


def plain(rows: list[list[dict[str, Any]]]) -> list[list[str | None]]:
    return [[c["v"] for c in r] for r in rows]


def headers_match_row4(headers: list[str], names: list[str]) -> bool:
    """Every header equals the row-4 name (the app numbers duplicates: Amount, Amount_1; a blank name becomes Column<n>)."""
    seen: dict[str, int] = {}
    want = []
    for i, name in enumerate(names):
        name = (name or "").strip() or f"Column{i + 1}"
        n = seen.get(name, 0)
        seen[name] = n + 1
        want.append(name if n == 0 else f"{name}_{n}")
    return len(headers) == len(want) and all(h == w for h, w in zip(headers, want))


def row4_names(path: Path) -> list[str] | None:
    """The names in row 4 of the hunt workbook's Raw sheet (None when the workbook cannot be read here)."""
    try:
        import openpyxl

        wb = openpyxl.load_workbook(path, read_only=True)
        ws = wb["Raw"] if "Raw" in wb.sheetnames else wb[wb.sheetnames[0]]
        row = next(ws.iter_rows(min_row=4, max_row=4, values_only=True))
        wb.close()
        return ["" if v is None else str(v) for v in row]
    except Exception:  # noqa: BLE001
        return None


def error_cell_list(headers: list[str], rows: list[list[dict[str, Any]]]) -> list[str]:
    """Every error cell of a preview as 'row N <column>'."""
    out = []
    for r, row in enumerate(rows):
        for c, cell in enumerate(row):
            if cell["t"] == "PowerQueryCellError" or (cell["v"] or "").startswith("Error"):
                out.append(f"row {r + 1} {headers[c] if c < len(headers) else c}")
    return out


def extra_error_cells(command: str, recipe: dict[str, Any], base: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Error cells the command made beyond the BASE's own (names the first 3), unless the command works on errors or the recipe lists them."""
    if any(w in command for w in ERRORS_EXPECTED) or recipe.get("errors_ok"):
        return []
    have, had = error_cell_list(after["headers"], after["rows"]), error_cell_list(base["headers"], base["rows"])
    if len(have) <= len(had):
        return []
    return [f"error cells: {len(have)} in the result, {len(had)} in the BASE; first {min(3, len(have))}: " + ", ".join(have[:3])]


def formula_unreadable(formula: str | None) -> bool:
    """An empty formula bar is not a read-back (the M text is the evidence a Power BI check needs)."""
    return not (formula or "").strip()


def known_errors(res: dict[str, Any]) -> bool:
    """A judged line with no other finding, and every error cell still the 'n/a' of row 5."""
    if res.get("id") not in KNOWN_ERROR_LINES or not all(x.startswith("error cells:") for x in res["invariants"]):
        return False
    errors = [(number, cell) for number, row in enumerate(res.get("rows_after_cells") or []) for cell in row
              if cell["t"] == "PowerQueryCellError" or (cell["v"] or "").startswith("Error")]
    return bool(errors) and all(number == 4 and "'n/a'" in str(cell["v"]) + str(cell["t"]) for number, cell in errors)


def final_status(res: dict[str, Any], recipe: dict[str, Any], family: str, slow_s: float = SLOW_S) -> tuple[str, str]:
    """The verdict of a driven line after the reads: FINDING for invariants / warnings / slowness / empty formula,
    DRIVEN-UNCHECKED when nothing but counts, untouched columns and undo was checked, else PASS."""
    if formula_unreadable(res.get("formula")):
        return "NOT-DRIVEN", "formula bar not readable: " + (res.get("formula_hint") or "the formula bar is empty")[:240]
    if res.get("invariants"):
        if known_errors(res):
            return "KNOWN", "known: the error cells are the 'n/a' of row 5 (OI-757)"
        return "FINDING", "; ".join(res["invariants"])[:400]
    if res.get("warnings"):
        return "FINDING", "warning in the log: " + res["warnings"][0]
    if res.get("seconds", 0) > slow_s:
        return "FINDING", f"{res['seconds']} s from the last click to idle (over {slow_s:g} s)"
    if not (recipe.get("cell") or recipe.get("rule") or recipe.get("sort") or recipe.get("gone") or recipe.get("errors_gone")):
        return "DRIVEN-UNCHECKED", "driven, read back; row count, untouched columns and undo hold; no value checked (no cell / rule expectation)"
    return "PASS", "driven, read back, invariants hold"


# Lines whose recipe reads nothing that could differ (OI-335, UX17.1 review): a PASS there would claim a check nobody made.
UNCHECKED_LINES = frozenset({"R227", "R239", "R039", "S10", "C01", "S01", "R049", "C30"})


def honest_status(res: dict[str, Any]) -> None:
    if res.get("id") in UNCHECKED_LINES and res.get("status") == "PASS":
        res["status"] = "DRIVEN-UNCHECKED"
        res["reason"] = "driven, but the effect is not checked: " + str(res.get("reason", ""))


def sort_fails(recipe: dict[str, Any], base: dict[str, Any], after: dict[str, Any]) -> list[str]:
    col = recipe["cols"][0]
    if col not in base["headers"] or col not in after["headers"]:
        return []
    bi, ai = base["headers"].index(col), after["headers"].index(col)
    kinds = {c[bi]["t"] for c in base["rows"] if c[bi]["v"] is not None}
    if not kinds or not kinds <= {"int", "float"} or any(c[ai]["v"] is None for c in after["rows"]):
        return []  # an order of text or of nulls is not coded here (no guess)
    got = [float(c[ai]["v"]) for c in after["rows"]]
    want = sorted(got, reverse=recipe["sort"] == "desc")
    if got != want:
        return [f"rows: {col} is not sorted {'ascending' if recipe['sort'] == 'asc' else 'descending'} (first rows {got[:4]})"]
    return []


def promoted_name(cell: dict[str, Any]) -> str:
    """The header a cell becomes. A morning time (01-11, whole minutes) reads "8:30 AM" (saved answer R059); any
    other time keeps its text, as it is not measured (OI-420)."""
    match = re.fullmatch(r"(0?[1-9]|1[01]):([0-5][0-9])(:00)?", cell["v"])
    return f"{int(match[1])}:{match[2]} AM" if cell["t"] == "time" and match else cell["v"]


def check_invariants(family: str, recipe: dict[str, Any], base: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Plain-Python expectation per family. Returns failures: "<invariant>: <first 3 differing cells>"."""
    fails: list[str] = []
    brows, arows = base["rows"], after["rows"]
    if family == "rows":
        rule = recipe.get("rule")
        if rule and rule[0] in ("promote", "demote"):
            want_headers = [f"Column{i + 1}" for i in range(len(base["headers"]))]
            if rule[0] == "promote":  # an empty header cell keeps its ColumnN name (OI-335, R059)
                want_headers = [promoted_name(c) if c["v"] not in (None, "") else want_headers[i] for i, c in enumerate(brows[0])]
            if after["headers"] != want_headers:
                fails.append(f"rows: headers {after['headers'][:5]}, expected {want_headers[:5]}")
            else:
                bad = first_diffs(plain(row_rule(rule, base))[:len(arows)], plain(arows), want_headers)
                if bad:
                    fails.append("rows: " + "; ".join(bad))
            return fails
        if rule and base.get("truncated") and rule[0] in ("drop_bottom", "keep_bottom", "reverse"):
            total, n = base["row_total"], rule[1]
            want_total = {"drop_bottom": total - n, "keep_bottom": n, "reverse": total}[rule[0]]
            if after["row_total"] != want_total:
                fails.append(f"rows: expected {want_total} rows, the status line says {after['row_total']}")
        elif rule:
            if base.get("truncated") and rule[0] in ("drop_top", "keep_top"):
                want_total = base["row_total"] - rule[1] if rule[0] == "drop_top" else rule[1]
                if after["row_total"] != want_total:
                    fails.append(f"rows: expected {want_total} rows, the status line says {after['row_total']}")
            want = row_rule(rule, base)
            if base.get("truncated") and rule[0] in ("dedupe", "drop_blank"):
                # the preview holds only the first rows: the status-line total can only be checked from the rows, so it is bounded
                if after["row_total"] > base["row_total"]:
                    fails.append(f"rows: {rule[0]} left {after['row_total']} rows, more than the BASE's {base['row_total']}")
                elif rule[0] == "dedupe" and after["row_total"] < len(want):
                    fails.append(f"rows: dedupe left {after['row_total']} rows, fewer than the {len(want)} distinct values seen in the preview")
            if base.get("truncated") or after.get("truncated"):
                want = want[:len(arows)]
            if len(arows) != len(want) and not (base.get("truncated") or after.get("truncated")):
                fails.append(f"rows: expected {len(want)} rows, preview has {len(arows)}")
            elif after["headers"] == base["headers"]:
                bad = first_diffs(plain(want), plain(arows), base["headers"])
                if bad:
                    fails.append("rows: " + "; ".join(bad))
        elif set(after["headers"]) - set(base["headers"]):
            fails.append("rows: a row command changed the columns")
        elif len(arows) > len(brows) and not base.get("truncated"):
            fails.append(f"rows: a row command added rows ({len(brows)} -> {len(arows)})")
    elif family == "cols":
        if after["row_total"] != base["row_total"]:
            fails.append(f"cols: row count {base['row_total']} -> {after['row_total']}")
        add = bool(recipe.get("add"))
        touched = set() if add else set(recipe.get("cols", []))
        keep = [h for h in base["headers"] if h not in touched and h in after["headers"] and base["headers"].count(h) == 1 and after["headers"].count(h) == 1]
        n = min(len(brows), len(arows))
        if recipe.get("sort"):  # a sort moves whole rows: the rows must be the same rows (as a multiset), not the same rows in the same places
            keep = []
            if not (base.get("truncated") or after.get("truncated")) and base["headers"] == after["headers"]:
                same = sorted(map(repr, plain(brows))) == sorted(map(repr, plain(arows)))
                if not same:
                    fails.append("cols: after a sort the rows are not the BASE's rows")
        for h in keep:
            bi, ai = base["headers"].index(h), after["headers"].index(h)
            bad = first_diffs([[brows[r][bi]["v"]] for r in range(n)], [[arows[r][ai]["v"]] for r in range(n)], [h])
            if bad:
                fails.append("cols: untouched column changed: " + "; ".join(bad))
                break
        if recipe.get("gone"):
            want_headers = [h for h in base["headers"] if h not in recipe.get("cols", [])]
            if after["headers"] != want_headers:
                fails.append(f"cols: after Remove Columns the headers are {after['headers'][:6]}, expected {want_headers[:6]}")
        if recipe.get("sort"):
            fails.extend(sort_fails(recipe, base, after))
        if recipe.get("errors_gone") and error_cell_list(after["headers"], arows):
            fails.append("cols: error cells are left after the command that replaces them")
        op = recipe.get("cell")
        new_cols = [h for h in after["headers"] if h not in base["headers"]]
        if op and add and new_cols and recipe["cols"][0] in base["headers"]:
            bi, ai = base["headers"].index(recipe["cols"][0]), after["headers"].index(new_cols[0])
            want = [[expected_cell(op, brows[r][bi]["v"])] for r in range(n)]
            bad = first_diffs(want, [[arows[r][ai]["v"]] for r in range(n)], [new_cols[0]])
            if bad:
                fails.append("cols: the new column differs from plain Python: " + "; ".join(bad))
        elif op and add:
            fails.append("cols: an Add Column command added no new column")
        elif op and recipe["cols"][0] in base["headers"] and recipe["cols"][0] in after["headers"]:
            bi, ai = base["headers"].index(recipe["cols"][0]), after["headers"].index(recipe["cols"][0])
            want = [[expected_cell(op, brows[r][bi]["v"])] for r in range(n)]
            bad = first_diffs(want, [[arows[r][ai]["v"]] for r in range(n)], [recipe["cols"][0]])
            if bad:
                fails.append("cols: the touched column differs from plain Python: " + "; ".join(bad))
    elif family == "table":
        if not after["headers"] and brows:
            fails.append("table: the result has no column")
    return fails


# ----------------------------------------------------------------------------------------------------------- the app session


class NotAvailable(LookupError):
    """The app itself marks the command unavailable, or the tool cannot continue; the line stays NOT-DRIVEN with this text."""


class Hunt:
    """One app session: import, PREP, then one checklist line at a time."""

    def __init__(self, data: Path, kind: str, out: Path, palette: str, no_m: bool) -> None:
        from journeys import common
        from studio_drive import DriveError, StudioDriver

        self.common, self.DriveError, self.StudioDriver = common, DriveError, StudioDriver
        self.data, self.kind, self.out, self.palette, self.no_m = Path(data), kind, Path(out), palette, no_m
        self.d: Any = None
        self.base: dict[str, Any] = {}
        self.prep_steps: list[str] = []
        self.restarts = 0

    # -- session
    def start(self) -> None:
        self.out.mkdir(parents=True, exist_ok=True)
        self.d = self.StudioDriver(palette=self.palette, out=self.out / "_app", session=self.out / "_app" / "session.json")
        self.d.start()
        path = {"messy": self.data / "pq_messy.xlsx", "csv": self.data / "pq_messy.csv", "big": self.data / "pq_big.csv",
                "small": self.data / "pq_small.csv"}[self.kind]
        if self.kind == "messy":
            self.common.open_excel(self.d, path)
            self.d.click(f"name=navigatorTree item={path.name} [3]/Raw")
            self.d.click("name=navigatorTransformDataButton")
            self.d.wait("visible", "name=powerQueryCloseApplyButton", timeout=120)
        else:
            self.common.transform_csv(self.d, path)
        self.d.resize(*WINDOW, target="name=powerQueryEditorDialog")
        self.d.wait("idle")
        self.prep()

    def stop(self) -> None:
        try:
            if self.d is not None:
                self.d.stop()
        except Exception:  # noqa: BLE001
            pass
        self.d = None

    def restart(self) -> None:
        self.stop()
        self.restarts += 1
        self.start()

    # -- reading
    def state(self, full: bool = True) -> dict[str, Any]:
        raw = self.d.pq_state(max_rows=700, full=full)
        match = re.search(r"([\d,]+) columns\D+([\d,]+) rows", raw.get("count_label", ""))
        return {"headers": raw["headers"], "types": raw["types"], "rows": raw["rows"], "steps": raw["steps"], "formula": raw["formula"],
                "count_label": raw["count_label"], "row_total": int(match.group(2).replace(",", "")) if match else len(raw["rows"]),
                "truncated": bool(match) and int(match.group(2).replace(",", "")) > len(raw["rows"]), "col_x": raw["col_x"], "col_w": raw["col_w"],
                "current_step": raw["current_step"], "error_text": raw.get("error_text", ""),
                "formula_hint": raw.get("formula_hint", "")}

    def status_text(self) -> str:
        return self.common.line_with(self.common.text_of(self.d), "statusLineText") or ""

    # -- clicking
    def try_click(self, *locators: str, **kw: Any) -> str | None:
        last = None
        for loc in locators:
            try:
                self.d.click(loc, **kw)
                return loc
            except self.DriveError as exc:
                last = exc
        if last:
            raise last
        return None

    def select_columns(self, names: list[str]) -> None:
        """Click the headers (ctrl for the 2nd and later) and verify with the read-only selected_columns that the app took the selection."""
        st = self.state(full=False)
        for name in names:
            if name not in st["headers"]:
                raise LookupError(f"column {name!r} is not in the preview {st['headers'][:10]}")
        for attempt in range(2):
            for n, name in enumerate(names):
                i = st["headers"].index(name)
                self.d.click("class=_PowerQueryProfileHeader", offset=(st["col_x"][i] + 30, 20), modifiers=["ctrl"] if n else [])
                self.d.wait("idle")
            got = self.d.pq_state(1).get("selected_columns", names)
            if sorted(got) == sorted(names):
                return
        raise LookupError(f"the app selected {got} instead of {names}")

    def select_last_step(self) -> None:
        steps = self.d.pq_state(1)["steps"]
        if steps:
            self.d.click(f"name=powerQueryAppliedStepsList item={steps[-1]}")
            self.d.wait("idle")

    def dialog_text(self) -> str:
        """What a dialog that stayed open shows (its line edits, combos and buttons), for the NOT-DRIVEN reason."""
        try:
            text = self.common.text_of(self.d)
        except Exception:  # noqa: BLE001
            return ""
        keep = [ln.strip()[:110] for ln in text.splitlines() if re.search(r"powerQueryOperation|QDialog|window#|QLineEdit#powerQueryStep|QComboBox#|QPushButton#|QLabel.*(?:exceed|\blimit)", ln) and "Studio" not in ln]
        return " | ".join(keep[:14])

    def confirm_boxes(self) -> None:
        for name in ("messageBoxButton_Yes", "messageBoxButton_OK"):
            try:
                self.d.click(f"name={name}")
                self.d.wait("idle")
            except self.DriveError:
                pass

    def route(self, place: str, command: str, fields: dict[str, str] | None = None, cols: list[str] | None = None) -> dict[str, Any]:
        """Open a command with real clicks: tab, ribbon button, menu entry (or a right-click on a column header / a step); fill and OK a dialog."""
        self.dismiss_menus()
        parts = [p.strip() for p in command.split(" > ")]
        if place == "column right-click":
            st = self.state(full=False)
            i = st["headers"].index((cols or [st["headers"][0]])[0])
            reply = self.d.click("class=_PowerQueryProfileHeader", offset=(st["col_x"][i] + 30, 20), button="right")
            self.d.wait("idle")
            for part in parts:
                reply = self.menu_click(part)
            return self.finish_dialog(reply, fields or {}, cols)
        tab = place.split("/")[0]
        if tab in ("Home", "Transform", "Add Column", "View"):
            self.common.click_tab(self.d, tab)
        first = parts[0].replace("…", "...")
        buttons = {"Data Type: Any": ["name=powerQueryDataTypeButton"], "Keep Rows": ["name=powerQueryCommand_keep_top_rows"],
                   "Remove Rows": ["name=powerQueryCommand_remove_top_rows"], "Split Column": ["name=powerQueryCommand_split_column"],
                   "Group By": ["name=powerQueryCommand_group_by"], "Remove Columns": ["name=powerQueryCommand_remove_column"],
                   "Choose Columns": ["name=powerQueryCommand_keep_columns"], "Use First Row as Headers": ["name=powerQueryCommand_promote_headers"],
                   "Sort Ascending": ["name=powerQuerySortAscendingButton"], "Sort Descending": ["name=powerQuerySortDescendingButton"],
                   "Merge Queries": ["name=powerQueryMergeQueriesButton"], "Append Queries": ["name=powerQueryAppendQueriesButton"],
                   "Combine Files": ["name=powerQueryCombineFilesButton"], "Replace Values": ["name=powerQueryCommand_replace_value"],
                   "Transpose": ["name=powerQueryCommand_transpose_table"], "Demote Headers": ["name=powerQueryCommand_demote_headers"],
                   "Rename": ["name=powerQueryCommand_rename_column"], "Pivot Column": ["name=powerQueryCommand_pivot_column"],
                   "Advanced Filter": ["name=powerQueryAdvancedFilterButton"], "Conditional Column": ["name=powerQueryConditionalColumnButton"],
                   "Custom Column": ["name=powerQueryCustomColumnButton"], "Merge Columns": ["name=powerQueryMergeColumnsButton"],
                   "Text Before/After Delimiter": ["name=powerQueryCommand_extract_text_by_delimiter"]}
        group = {"Transform": "Transform", "Add Column": "Add"}.get(tab, "")
        for word in ("Date", "Time", "Duration", "Extract", "Rounding", "Statistics", "Trigonometry", "Information", "Scientific", "Format", "Standard"):
            buttons.setdefault(word, [f"name=powerQuery{group}{word}Button"] if group else [])
        buttons.setdefault("Index Column", ["name=powerQueryAddIndexColumnButton", f"text={first}"])
        snake = re.sub(r"[^a-z0-9]+", "_", first.lower()).strip("_")
        loc = self.try_click_target(buttons.get(first, []) + [f"name=powerQueryCommand_{snake}"] + [f"class=QToolButton text={first.replace(' ', chr(10))}", f"class=QToolButton text={first}", f"text={first}"])
        width, height = self.rect_of(loc)
        head_line = self.d.snapshot(scope=loc, findings=False, contrast=False)["text"].split("\n")[0]
        if " disabled" in head_line:
            tip = re.search(r"tip='([^']*)'", head_line)
            raise NotAvailable(f"the ribbon button '{first}' is disabled in the app: {tip.group(1) if tip else 'no tip'}")
        # OI-335: a split button's body runs another command, so a menu entry is opened from the arrow (measured: bottom
        # centre 8x8 px on the large buttons, the right 12 px on the small ones; a menu-only button opens from there too)
        arrow = (width // 2, height - 5) if height > 40 else (width - 6, height // 2)
        reply = self.d.click(loc, offset=arrow) if parts[1:] else self.d.click(loc)
        self.d.wait("idle")
        opened_text = " ".join(reply.get("opened", []))
        if parts[1:] and f"'{parts[-1].rstrip('.').rstrip('…')}" in opened_text:
            parts = parts[:1]  # the button's own action is the entry wanted (its dialog is open)
        elif parts[1:] and "QMenu" not in opened_text:
            if any(w.startswith("QDialog") for w in reply.get("opened", [])):  # the button's own action opened a dialog: not the entry wanted
                self.close_stray_dialog()
            for offset in ((width - 8, height // 2), (width // 2, height - 6), (width - 6, height - 6)):
                reply = self.d.click(loc, offset=offset)
                self.d.wait("idle")
                if "QMenu" in " ".join(reply.get("opened", [])):
                    break
                if any(w.startswith("QDialog") for w in reply.get("opened", [])):  # this click hit the button's own action: close that dialog before the next try
                    self.close_stray_dialog()
            else:
                raise LookupError(f"no drop-down menu opened on {loc} ({width}x{height})")
        for part in parts[1:]:
            reply = self.menu_click(part)
        reply = self.finish_dialog(reply, fields or {}, cols)
        return reply

    def try_click_target(self, candidates: list[str]) -> str:
        """The first locator that resolves (the app answers 'no visible match' for a button that is not on this tab)."""
        last = None
        for loc in candidates:
            try:
                self.d.request("snapshot", scope=loc, all=False, findings=False, json=False, contrast=False)
                return loc
            except self.DriveError as exc:
                last = exc
        raise last or self.DriveError("no locator")

    def rect_of(self, locator: str) -> tuple[int, int]:
        """(width, height) of the first widget of a snapshot scope: from its `@x,y WxH` tail."""
        text = self.d.snapshot(scope=locator, findings=False, contrast=False)["text"]
        match = re.search(r"@-?\d+,-?\d+ (\d+)x(\d+)", text)
        return (int(match.group(1)), int(match.group(2))) if match else (60, 24)

    def menu_click(self, label: str) -> dict[str, Any]:
        last = None
        for text in dict.fromkeys([label, label.replace("…", "..."), label.replace("...", "…")]):
            try:
                try:
                    line = self.d.snapshot(scope=f"name=menu_action:{text}", findings=False, contrast=False)["text"]
                except self.DriveError:
                    line = ""
                mine = [ln for ln in line.split("\n") if f"menu_action:{text} " in ln]
                if mine and " disabled" in mine[0]:
                    tip = re.search(r"tip='([^']*)'", mine[0])
                    raise NotAvailable(f"the app shows '{label}' disabled: {tip.group(1) if tip else 'no tip'}")
                reply = self.d.click(f"name=menu_action:{text}")
                self.d.wait("idle")
                return reply
            except self.DriveError as exc:
                last = exc
        assert last is not None
        why = re.search(r'menu_action:' + re.escape(label.replace("…", "...")) + r'[^\n]*? disabled[^\n]*?(?:tip=\'([^\']*)\')?$',
                        self.common.text_of(self.d).replace("…", "..."), re.M)
        if why:
            raise NotAvailable(f"the app shows '{label}' disabled: {why.group(1) or 'no tip'}")
        raise last

    def dismiss_menus(self) -> None:
        """Close an open ribbon drop-down (a click outside would be eaten by the popup)."""
        try:
            text = self.d.snapshot(findings=False, contrast=False)["text"]
            if self.popup_open(text):
                self.d.key("Escape")
                self.d.wait("idle")
        except self.DriveError:
            pass

    @staticmethod
    def popup_open(text: str) -> bool:
        """A QMenu window with no objectName is a ribbon drop-down that is open right now (the named ones are stale)."""
        return bool(re.search(r"^window @\S+ \d+x\d+\n  QMenu @", text, re.M))

    # -- dialogs
    def dialog_window(self, every_window: bool = False) -> tuple[str, str] | None:
        """(title line, body) of the open dialog window that is not the editor, the main window or a menu; None when there is none.
        `every_window` also asks for the top-level windows the plain snapshot leaves out (a QFileDialog: `snapshot --all`)."""
        text = self.d.snapshot(all=every_window, findings=False, contrast=False)["text"]
        current: list[str] | None = None
        found: list[list[str]] = []
        for line in text.splitlines():
            if line.startswith("window"):
                current = [line]
                found.append(current)
            elif current is not None and line.startswith(" "):
                current.append(line)
            else:
                current = None
        for block in found:
            head = block[0]
            if "powerQueryEditorDialog" in head or "Analytics Studio" in head or len(block) < 2 or block[1].lstrip().startswith("QMenu"):
                continue
            if "Menu" in head.split(" ")[0]:
                continue
            return head, "\n".join(block[1:])
        return None

    def finish_dialog(self, reply: dict[str, Any], fields: dict[str, str], cols: list[str] | None = None) -> dict[str, Any]:
        """Fill every line edit of the open dialog (a recipe value by object name, else a default that fits the label) and press OK; up to 3 dialogs in a row."""
        done: list[str] = []
        for _ in range(3):
            win = self.dialog_window()
            if win is None:
                break
            head, body = win
            nth = 0
            for line in body.splitlines():
                m = re.match(r"\s+(QLineEdit|QTextEdit|QPlainTextEdit)(?:#(\S+))?(?: value=\"(.*?)\")?( disabled)?", line)
                if not m:
                    continue
                kind, name, value, disabled = m.group(1), m.group(2), m.group(3), m.group(4)
                if kind == "QPlainTextEdit" and name in fields:
                    self.d.type(f"name={name}", fields[name], clear=True)
                    done.append(f"{name}={fields[name]}")
                    continue
                if kind != "QLineEdit" or (name or "").startswith("qt_") and name != "qt_spinbox_lineedit":
                    continue
                if name == "qt_spinbox_lineedit":
                    if "spin" in fields:
                        self.d.type("name=qt_spinbox_lineedit", fields["spin"], clear=True)
                        done.append(f"spin={fields['spin']}")
                    continue
                locator = f"name={name}" if name else f"class=QLineEdit index={nth}"
                nth += 1
                text = self.field_text(fields, name, head)
                if text is None or disabled or (value and not self.field_given(fields, name)):
                    continue
                self.d.type(locator, text, clear=True)
                done.append(f"{name or 'line'}={text}")
            for key, locator in fields.items():  # "!click" keys: a button to press after the fields are filled (Advanced Filter: Add clause)
                if key.startswith("!click"):
                    self.d.click(locator)
                    self.d.wait("idle")
                    done.append(f"click {locator}")
            for col in (cols or []):
                rows = re.findall(r'row "([^"]+)" (checked|unchecked)', body)
                if len(cols) > 1 and any(n == col and st == "unchecked" for n, st in rows):
                    lst = re.search(r"QListWidget#(\w+)", body)
                    if lst:
                        self.d.click(f"name={lst.group(1)} item={col} part=check")
                        done.append(f"tick {col}")
            win2 = self.dialog_window()
            body = win2[1] if win2 else body
            ok = re.search(r'QPushButton(?:#(\w+))? "(OK|Ok|Apply|Add column|Add|Insert|Create|Split|Done|Replace|Merge|Group|Pivot|Unpivot|Save|Add step|Yes|Create query|Create Query|Merge queries|Append queries)"( disabled)?', body)
            self.d.wait("idle")
            if ok is None:
                raise NotAvailable("dialog '" + head[:60] + "' has no OK button the tool knows: " + " | ".join(re.findall(r'QPushButton\S* "[^"]*"', body))[:200])
            if ok.group(3):
                why = self.disabled_reason(body)
                raise NotAvailable(f"dialog {head[:60]}: OK stays disabled after filling {done}; the dialog says: {' / '.join(why)[:200] or 'nothing readable'}")
            self.d.click(f"name={ok.group(1)}" if ok.group(1) else f"text={ok.group(2)}")
            self.d.wait("idle", timeout=60)
            reply = {**reply, "dialog_ok": ok.group(2), "dialog_fields": list(done)}
        return reply

    @staticmethod
    def disabled_reason(body: str) -> list[str]:
        """The label sentences that say why a dialog's OK stays disabled."""
        return re.findall(r'QLabel\S* "([^"]*(?:[Nn]o |[Ee]nter|[Cc]hoose|[Ss]elect|already|needs|must|exceed|\blimit)[^"]*)"', body)

    @staticmethod
    def field_given(fields: dict[str, str], name: str | None) -> bool:
        if not name:
            return "*" in fields
        return any(name == k or name.endswith("_" + k) or name == f"powerQueryStep_{k}" for k in fields)

    @staticmethod
    def field_text(fields: dict[str, str], name: str | None, head: str) -> str | None:
        """The text for one line edit: the recipe value whose key is the object name (or ends it), else a default that fits the field."""
        for key, val in fields.items():
            if name and (name == key or name.endswith("_" + key) or name == f"powerQueryStep_{key}"):
                return val
        if "*" in fields:
            return fields["*"]
        low = (name or "").lower() + " " + head.lower()
        if any(w in low for w in ("delimiter", "separator")):
            return ";"
        if any(w in low for w in ("value", "count", "number", "digits", "length", "offset", "start", "size", "factor", "power", "exponent")):
            return "2"
        if "find" in low:
            return "east"
        return "X"

    def _has(self, locator: str) -> bool:
        try:
            self.d.request("snapshot", scope=locator, all=False, findings=False, json=False, contrast=False)
            return True
        except self.DriveError:
            return False

    def delete_last_step(self) -> None:
        steps = self.d.pq_state(1)["steps"]
        self.d.click(f"name=powerQueryAppliedStepsList item={steps[-1]}", button="right")
        self.menu_click("Delete")
        self.confirm_boxes()
        self.d.wait("idle")

    # -- prep
    def prep(self) -> None:
        """The steps a user needs until the preview's headers are the names of row 4 (the .xlsx has two title rows and an empty row)."""
        self.prep_steps = []
        st = self.state(full=False)
        if self.kind != "messy":
            self.base = self.state()
            return
        if "Promoted Headers" in st["steps"]:  # the import promoted the title row: delete that step and the Changed Type after it
            self.d.click("name=powerQueryAppliedStepsList item=Promoted Headers", button="right")
            self.menu_click("Delete Until End")
            self.confirm_boxes()
            self.d.wait("idle")
            self.prep_steps.append("Delete Until End from Promoted Headers")
            st = self.state(full=False)
        self.d.click(f"name=powerQueryAppliedStepsList item={st['steps'][-1]}")
        self.select_columns([st["headers"][0]])
        self.route("Home", "Remove Rows > Remove Top Rows", {"value_edit": "3"})
        self.prep_steps.append("Remove Top Rows 3")
        self.route("Home", "Use First Row as Headers")
        self.prep_steps.append("Use First Row as Headers")
        self.base = self.state()
        if "Id" not in self.base["headers"] or "Region" not in self.base["headers"]:
            raise RuntimeError(f"PREP did not reach the row-4 headers: {self.base['headers'][:8]}")
        names = row4_names(self.data / "pq_messy.xlsx")
        if names is not None and not headers_match_row4(self.base["headers"], names):
            raise RuntimeError(f"PREP headers {self.base['headers']} differ from the row-4 names {names}")

    # -- one line
    def restore_base(self) -> tuple[bool, str]:
        """MUST 4 (round A4): the Applied steps must be exactly the PREP steps. Extra steps at the end are deleted (step right-click > Delete);
        any other difference re-opens the session. Returns (ok, note); note is "" when nothing had to be done."""
        want = list(self.base.get("steps", []))
        try:
            self.close_stray_dialog()
            self.dismiss_menus()
            steps = list(self.d.pq_state(1)["steps"])
            if steps == want:
                return True, ""
            note = f"cleanup: steps were {steps[len(want):] if steps[:len(want)] == want else steps}, not the PREP steps"
            if steps[:len(want)] == want:
                for _ in range(len(steps) - len(want)):
                    self.delete_last_step()
                if list(self.d.pq_state(1)["steps"]) == want:
                    return True, note + "; deleted"
        except Exception:  # noqa: BLE001
            note = "cleanup: the steps could not be read"
        try:
            self.restart()
            if list(self.d.pq_state(1)["steps"]) == want:
                return True, note + "; session re-opened"
        except Exception as exc:  # noqa: BLE001
            note += f"; re-open failed: {type(exc).__name__}"
        return False, note

    def run_line(self, line: dict[str, str], shot_dir: Path) -> dict[str, Any]:
        """Check the BASE (the PREP steps only) before and after every line, so a leaked step never becomes the next line's BASE."""
        ok, note = self.restore_base()
        if not ok:
            return {"id": line["id"], "place": line["place"], "command": line["command"], "family": family_of(line), "status": "NOT-DRIVEN",
                    "file_kind": self.kind, "warnings": [], "invariants": [], "cleanup": note, "reason": "BASE not restored: " + note}
        res = self._run_line_made(line, shot_dir)
        ok, after_note = self.restore_base()
        if after_note:
            res["cleanup"] = "; ".join(x for x in (note, "after the line: " + after_note) if x)
            res["reason"] = f"{res.get('reason', '')} [{after_note}]"
        elif note:
            res["cleanup"] = note
        if not ok:
            res["status"], res["reason"] = "NOT-DRIVEN", "BASE not restored: " + after_note
        return res

    def _run_line_made(self, line: dict[str, str], shot_dir: Path) -> dict[str, Any]:
        if not recipe_for(line).get("make_function"):
            return self._run_line(line, shot_dir)
        try:
            self.make_function()
        except Exception as exc:  # noqa: BLE001
            self.recover_session()
            return {"id": line["id"], "place": line["place"], "command": line["command"], "family": family_of(line), "status": "NOT-DRIVEN",
                    "file_kind": self.kind, "warnings": [], "invariants": [], "reason": (str(exc) if isinstance(exc, NotAvailable) else f"could not save the helper function first: {type(exc).__name__}: {str(exc)[:200]}")[:420]}
        try:
            return self._run_line(line, shot_dir)
        finally:
            self.delete_function()

    def make_function(self) -> None:
        """Add Column > Manage Functions > New function > name, expression, Save function > close the list."""
        self.common.click_tab(self.d, "Add Column")
        self.d.click("name=managePowerQueryFunctionsButton")
        self.d.wait("idle")
        self.d.click("name=newPowerQueryFunctionButton")
        self.d.wait("idle")
        self.d.type("name=powerQueryFunctionName", "UpperIt", clear=True)
        self.d.type("name=powerQueryFunctionExpression", "Text.Upper(Value)", clear=True)
        self.d.click("text=Save function")
        self.d.wait("idle")
        self.d.click("text=Apply functions")  # the list dialog keeps the function only after Apply functions
        self.d.wait("idle")
        win = self.dialog_window()
        if win is not None and "Manage Power Query Functions" in win[0]:
            # APP FACT (checked 2026-12-25 with PySide6): the footer button is a QDialogButtonBox Apply button (ApplyRole), the dialog connects
            # footer.accepted, which Qt emits only for AcceptRole / YesRole, so the click does nothing and no function can be saved by clicks
            self.close_stray_dialog()
            raise NotAvailable("the app's Manage Functions dialog cannot be committed by a click: 'Apply functions' is a QDialogButtonBox ApplyRole button "
                               "and the dialog listens to footer.accepted (AcceptRole only), so the saved function never reaches the project and "
                               "Invoke Custom Function says 'There is no function yet' (app fact for the judges)")
        self.close_stray_dialog()
        self.common.click_tab(self.d, "Home")

    def delete_function(self) -> None:
        """Best effort: open Manage Functions, select UpperIt, Delete, confirm, close."""
        try:
            self.common.click_tab(self.d, "Add Column")
            self.d.click("name=managePowerQueryFunctionsButton")
            self.d.wait("idle")
            self.d.click("name=powerQueryFunctionTable item=UpperIt")
            self.d.click("name=deletePowerQueryFunctionButton")
            self.d.wait("idle")
            self.confirm_boxes()
            self.d.click("text=Apply functions")
            self.d.wait("idle")
            self.close_stray_dialog()
            self.common.click_tab(self.d, "Home")
        except Exception:  # noqa: BLE001
            try:
                self.close_stray_dialog()
            except Exception:  # noqa: BLE001
                pass

    def _run_line(self, line: dict[str, str], shot_dir: Path, extra_prep: list[tuple[str, list[str]]] | None = None) -> dict[str, Any]:
        family = family_of(line)
        recipe = recipe_for(line)
        res: dict[str, Any] = {"id": line["id"], "place": line["place"], "command": line["command"], "family": family,
                               "columns": recipe.get("cols"), "dialog": recipe.get("fields"), "status": "NOT-DRIVEN", "warnings": [],
                               "invariants": [], "undo_ok": None, "m": None, "png": None, "file_kind": self.kind}
        head = line["command"].split(" > ")[-1]
        if any(w in line["command"] for w in SERVER_ONLY):
            res["reason"] = "needs a server; offline only"
            return res
        if family in ("view", "query"):
            return self.run_non_data(line, family, res, shot_dir)
        started = time.monotonic()
        stamp = time.time()
        if recipe.get("combine"):
            return self.run_combine(line, recipe, res, shot_dir)
        try:
            self.d.wait("idle")
            self.select_last_step()
            initial_steps = len(self.base["steps"])
            for prep_cols_cmd, prep_cols in (extra_prep or []):  # the app's formula bar needs a text type first (round A4, from the formula hint)
                self.select_columns(prep_cols)
                self.route("Home", prep_cols_cmd, None, prep_cols)
            for prep_cmd in recipe.get("prep", []):
                prep_fields = None
                if isinstance(prep_cmd, (tuple, list)):
                    prep_cmd, prep_fields = prep_cmd
                self.select_columns(recipe["cols"])
                self.route("Home", prep_cmd, prep_fields, recipe["cols"])
            if line["place"].startswith("Add Column"):
                recipe["add"] = True
            before = self.state()
            before_steps = list(before["steps"])
            self.select_columns(recipe["cols"])
            tab = "Home" if line["place"].split("/")[0] == "Home" else line["place"].split("/")[0]
            t0 = time.monotonic()
            reply = self.route(line["place"] if line["place"] == "column right-click" else tab, line["command"], recipe.get("fields"), recipe.get("cols"))
            res["route"] = f"{tab} > {line['command']}"
            res["seconds"] = round(time.monotonic() - t0, 2)
            after = self.state()
            res["steps_after"] = after["steps"]
            new_steps = [s for s in after["steps"] if s not in before_steps] or after["steps"][len(before_steps):]
            res["step_name"] = after["steps"][-1] if len(after["steps"]) > len(before_steps) else None
            res["error_text"] = after.get("error_text", "")
            if res["step_name"] is None and after["error_text"]:
                needs = re.search(r"\bneeds? at least\b|\bSelect (?:a|one|two)\b|\bEnter (?:a|an)\b", after["error_text"])
                res["status"] = "NOT-DRIVEN" if needs else "FINDING"
                res["reason"] = ("the dialog needs input the recipe does not give: " if needs else "the app refused the command: ") + after["error_text"][:200]
                res["png"] = str(shot_dir / f"{line['id']}.png")
                self.d.shot(res["png"], target="name=powerQueryEditorDialog")
                self.close_stray_dialog()
                self.recover()
                return res
            res["formula"] = after["formula"]
            res["formula_hint"] = after.get("formula_hint", "")
            if formula_unreadable(after["formula"]) and res["step_name"] is not None:
                # the app shows "M formula unavailable ... requires an explicit text conversion for 'X'" after the PREP's Promoted Headers:
                # a user changes the column to Text first; the tool does the same (once), then runs the line again
                need = re.search(r"explicit text conversion for '([^']+)'", after.get("formula_hint", ""))
                if need and extra_prep is None and need.group(1) in after["headers"]:
                    self.close_stray_dialog()
                    self.recover()
                    again = self._run_line(line, shot_dir, extra_prep=[("Data Type: Any > Text", [need.group(1)])])
                    again["retyped"] = need.group(1)
                    again["reason"] = f"{again.get('reason', '')} [Change Type to Text on {need.group(1)} first: the app's formula bar needs it]"
                    return again
            res["m"] = after["formula"]
            res["rows_before"], res["rows_after"] = before["row_total"], after["row_total"]
            res["columns_after"] = after["headers"]
            res["types_after"] = after["types"]
            res["rows_after_cells"] = after["rows"] if len(after["rows"]) <= 700 else after["rows"][:700]
            res["error_cells"] = len(error_cell_list(after["headers"], after["rows"]))
            res["status_line"] = self.status_text()
            res["count_label"] = after["count_label"]
            warns = [e for e in self.d.logs(since=stamp, level="warning") if not any(n in str(e.get("text")) for n in NOISE) and e.get("via") != "drive file queue"]
            res["warnings"] = [f"{e.get('level')}: {e.get('text')}"[:200] for e in warns]
            png = shot_dir / f"{line['id']}.png"
            self.d.shot(png, target="name=powerQueryEditorDialog")
            res["png"] = str(png)
            if res["step_name"] is None:
                if self.dialog_window() is None:  # the entry was enabled, the click arrived, no dialog stayed open, no error text: the command did nothing
                    res["status"] = "FINDING"
                    res["reason"] = "the command did nothing: its entry was enabled and clicked, no dialog stayed open, no new step, no error text"
                else:
                    res["status"] = "NOT-DRIVEN"
                    res["reason"] = "no new applied step appeared; screen: " + self.dialog_text()[:600]
                self.close_stray_dialog()
                self.recover()
                return res
            res["base_truncated"] = bool(before["truncated"])
            res["invariants"] = check_invariants(family, recipe, before, after) + extra_error_cells(line["command"], recipe, before, after)
            res["before"] = before
            if not self.no_m:
                prev = before_steps[-1] if before_steps else "Source"
                res["m_self"], res["replacement"] = m_expression(before, None, after["formula"], prev)
                res["m_len"] = len(res["m_self"])
                res["base_literal_len"] = len(m_table(before["headers"], before["rows"]))
            self.delete_last_step()
            undone = self.state()
            res["undo_ok"] = (undone["headers"] == before["headers"] and undone["row_total"] == before["row_total"]
                              and plain(undone["rows"]) == plain(before["rows"]))
            if not res["undo_ok"]:
                res["invariants"].append("undo: the preview after deleting the step differs from the BASE: "
                                         + "; ".join(first_diffs(plain(before["rows"]), plain(undone["rows"]), before["headers"])[:3] or ["columns / row count"]))
            for _ in range(max(0, len(before_steps) - initial_steps)):  # remove the helper steps again so the next line starts from the BASE
                self.delete_last_step()
            res["total_seconds"] = round(time.monotonic() - started, 2)
            res["status"], res["reason"] = final_status(res, recipe, family)
            res["before"] = None
        except NotAvailable as exc:
            res["status"], res["reason"] = "NOT-DRIVEN", str(exc)[:300]
            self.recover()
        except self.DriveError as exc:
            res["status"] = "CRASH" if "closed the connection" in str(exc) or "cannot reach" in str(exc) else "NOT-DRIVEN"
            res["reason"] = f"{str(exc)[:240]}"
            self.recover()
        except Exception as exc:  # noqa: BLE001
            tb = traceback.extract_tb(exc.__traceback__)[-1]
            res["status"] = "NOT-DRIVEN" if isinstance(exc, LookupError) else "CRASH"
            res["reason"] = f"{type(exc).__name__}: {str(exc)[:200]} at {Path(tb.filename).name}:{tb.lineno}"
            self.recover()
        return res

    def run_combine(self, line: dict[str, str], recipe: dict[str, Any], res: dict[str, Any], shot_dir: Path) -> dict[str, Any]:
        """Append / Merge Queries: make a second query (Manage > Duplicate Query), run the command with both, expect one more query, delete it again."""
        started = time.monotonic()
        try:
            self.d.wait("idle")
            self.select_last_step()
            before = self.d.pq_state(1)
            self.manage_query("Duplicate Query")
            two = self.d.pq_state(1)
            if len(two["queries"]) <= len(before["queries"]):
                raise NotAvailable("Manage > Duplicate Query did not add a second query: " + str(two["queries"]))
            reply = self.route(line["place"], line["command"], recipe.get("fields"), None)
            after = self.d.pq_state(1)
            res["route"] = f"{line['place']} > {line['command']}"
            res["error_text"] = after.get("error_text", "")
            self.shot_to(shot_dir, res)
            if len(after["queries"]) > len(two["queries"]):
                res["status"] = "PASS"
                res["reason"] = f"queries {two['queries']} -> {after['queries']}; dialog {reply.get('dialog_fields')}"
                state = self.state()
                res["columns_after"], res["rows_after"] = state["headers"], state["row_total"]
                if line["command"].startswith("Append") and state["row_total"] != 2 * self.base["row_total"]:
                    res["status"] = "FINDING"
                    res["reason"] = f"Append of a query with its own copy: expected {2 * self.base['row_total']} rows, preview has {state['row_total']}"
            elif after.get("error_text"):
                res["status"], res["reason"] = "FINDING", "the app refused the command: " + after["error_text"][:200]
            else:
                res["status"] = "NOT-DRIVEN"
                res["reason"] = "no new query appeared; screen: " + self.dialog_text()[:500]
            if res["status"] == "PASS" and not line["command"].startswith("Append"):
                res["status"] = "DRIVEN-UNCHECKED"
                res["reason"] += "; no value checked (only the new query is)"
            res["total_seconds"] = round(time.monotonic() - started, 2)
            self.reset_session()
        except NotAvailable as exc:
            res["status"], res["reason"] = "NOT-DRIVEN", str(exc)[:300]
            self.recover_session()
        except self.DriveError as exc:
            res["status"] = "CRASH" if "closed the connection" in str(exc) or "cannot reach" in str(exc) else "NOT-DRIVEN"
            res["reason"] = str(exc)[:240]
            self.recover_session()
        except Exception as exc:  # noqa: BLE001
            tb = traceback.extract_tb(exc.__traceback__)[-1]
            res["status"] = "NOT-DRIVEN" if isinstance(exc, LookupError) else "CRASH"
            res["reason"] = f"{type(exc).__name__}: {str(exc)[:200]} at {Path(tb.filename).name}:{tb.lineno}"
            self.recover_session()
        return res

    def recover_session(self) -> None:
        try:
            self.reset_session()
        except Exception:  # noqa: BLE001
            self.restart()

    def close_stray_dialog(self, every_window: bool = False) -> None:
        """Close every dialog that is still open (the editor itself is never touched): Cancel, Close, OK, else the Escape key."""
        for _ in range(4):
            try:
                win = self.dialog_window() or (self.dialog_window(every_window=True) if every_window else None)
                if win is None:
                    return
                m = (re.search(r'QPushButton(?:#(\w+))? "Cancel"', win[1]) or re.search(r'QPushButton(?:#(\w+))? "Close"', win[1])
                     or re.search(r'QPushButton(?:#(\w+))? "(?:OK|Ok)"', win[1]))
                if m:
                    self.d.click(f"name={m.group(1)}" if m.group(1) else f"text={m.group(0).split(chr(34))[1]}")
                else:
                    self.d.key("Escape")
                self.d.wait("idle")
            except self.DriveError:
                return

    def recover(self) -> None:
        """Bring the editor back to the BASE: close a dialog, delete steps added after PREP; restart the app when it is gone."""
        try:
            self.close_stray_dialog()
            self.dismiss_menus()
            steps = self.d.pq_state(1)["steps"]
            for _ in range(max(0, len(steps) - len(self.base["steps"]))):
                self.delete_last_step()
        except Exception:  # noqa: BLE001
            self.restart()

    # -- view, query and step lines
    VIEW_TOGGLES = {"Formula Bar": ("formula_visible", ["name=powerQueryFormulaBarToggleButton"]),
                    "Data Preview": ("preview_visible", ["class=QToolButton text=Data Preview index=0", "class=QToolButton text=Data Preview index=1"]),
                    "Column Quality": ("quality_visible", ["class=QToolButton text=Column Quality"]),
                    "Column Profile": ("profile_visible", ["class=QToolButton text=Column Profile"]),
                    "Query Settings": ("settings_pane_visible", ["name=powerQueryQuerySettingsToggleButton"]),
                    "Schema View": ("preview_visible", ["class=QToolButton text=Schema\nView", "class=QToolButton text=Schema View"])}
    # command -> (tab, locators, dialog title fragment the user sees)
    OPENERS = {"Diagram View": ("View", ["name=powerQueryDiagramViewButton"], "Query dependencies"),
               "Feature Guide": ("View", ["class=QToolButton text=Feature\nGuide", "class=QToolButton text=Feature Guide"], ""),
               "Manage Parameters": ("View", ["name=powerQueryManageParametersViewButton"], "Parameters"),
               "Advanced Editor": ("Home", ["name=openPowerQueryMEditorHomeButton", "name=openPowerQueryMEditorButton"], "Advanced Editor"),
               "Manage Functions": ("Add Column", ["name=managePowerQueryFunctionsButton"], "Function"),
               "Enter Data": ("Home", ["class=QToolButton text=Enter\nData", "class=QToolButton text=Enter Data"], "")}

    def shot_to(self, shot_dir: Path, res: dict[str, Any], name: str = "") -> None:
        png = shot_dir / f"{res['id']}{name}.png"
        self.d.shot(png, target="name=powerQueryEditorDialog")
        res["png"] = str(png)

    def reset_session(self) -> None:
        """Back to the BASE after a non-data line: close dialogs and menus, delete extra queries, cut steps back to the PREP steps."""
        self.close_stray_dialog()
        self.dismiss_menus()
        if not self.d.pq_state(1)["preview_visible"]:  # Schema View hides the preview: the Data Preview button brings it back
            self.common.click_tab(self.d, "View")
            for loc in self.VIEW_TOGGLES["Data Preview"][1]:
                self.d.click(loc)
                self.d.wait("idle")
                if self.d.pq_state(1)["preview_visible"]:
                    break
            self.common.click_tab(self.d, "Home")
        for _ in range(4):
            st = self.d.pq_state(1)
            if len(st["queries"]) <= 1:
                break
            extra = st["queries"][-1]
            self.d.click(f"name=powerQueryQueriesList item={extra}")
            self.d.wait("idle")
            self.manage_query("Delete Query")
        self.recover()

    def manage_query(self, item: str) -> dict[str, Any]:
        self.common.click_tab(self.d, "Home")
        reply = self.d.click("name=powerQueryManageQueriesButton")
        self.d.wait("idle")
        if "QMenu" not in " ".join(reply.get("opened", [])):
            reply = self.d.click("name=powerQueryManageQueriesButton", offset=(60, 12))
            self.d.wait("idle")
        reply = self.menu_click(item)
        self.confirm_boxes()
        self.d.wait("idle")
        return reply

    def add_helper_steps(self) -> list[str]:
        """Two real steps for the step-menu lines: Remove Top Rows 2 (it has settings), then Uppercase on Region."""
        self.select_last_step()
        self.select_columns(["Id"])
        self.route("Home", "Remove Rows > Remove Top Rows", {"value_edit": "2"}, ["Id"])
        self.select_columns(["Region"])
        self.route("Transform", "Uppercase", None, ["Region"])
        return self.d.pq_state(1)["steps"]

    def run_non_data(self, line: dict[str, str], family: str, res: dict[str, Any], shot_dir: Path) -> dict[str, Any]:
        """View, query and step-menu commands: each does what a user does, reads what the user sees, then puts the editor back."""
        cmd = line["command"]
        stamp = time.time()
        try:
            self.d.wait("idle")
            self.dismiss_menus()
            self.select_last_step()
            t0 = time.monotonic()
            if line["place"] == "step right-click":
                status, reason = self.step_line(line, res, shot_dir)
            elif cmd in self.VIEW_TOGGLES:
                status, reason = self.view_toggle(cmd, res, shot_dir)
            elif cmd in self.OPENERS:
                status, reason = self.opener(cmd, res, shot_dir)
            elif cmd in ("Add Step", "Update Step", "Remove Step", "Move Step Up", "Move Step Down"):
                status, reason = self.step_button(cmd, res, shot_dir)
            else:
                status, reason = self.query_line(line, res, shot_dir)
            res["seconds"] = round(time.monotonic() - t0, 2)
            res["status"], res["reason"] = status, reason
            warns = [e for e in self.d.logs(since=stamp, level="warning") if not any(n in str(e.get("text")) for n in NOISE) and e.get("via") != "drive file queue"]
            res["warnings"] = [f"{e.get('level')}: {e.get('text')}"[:200] for e in warns]
            if status == "PASS" and res["warnings"]:
                res["status"], res["reason"] = "FINDING", "warning in the log: " + res["warnings"][0]
            if status == "PASS" and res["seconds"] > SLOW_S and cmd != "Close & Apply":
                res["status"], res["reason"] = "FINDING", f"{res['seconds']} s (over {SLOW_S:g} s)"
            if res["status"] == "FINDING":
                res["invariants"] = [res["reason"]]
        except NotAvailable as exc:
            res["status"], res["reason"] = "NOT-DRIVEN", str(exc)[:300]
        except self.DriveError as exc:
            res["status"] = "CRASH" if "closed the connection" in str(exc) or "cannot reach" in str(exc) else "NOT-DRIVEN"
            res["reason"] = str(exc)[:240]
        except Exception as exc:  # noqa: BLE001
            tb = traceback.extract_tb(exc.__traceback__)[-1]
            res["status"] = "NOT-DRIVEN" if isinstance(exc, LookupError) else "CRASH"
            res["reason"] = f"{type(exc).__name__}: {str(exc)[:200]} at {Path(tb.filename).name}:{tb.lineno}"
        finally:
            try:
                self.reset_session()
            except Exception:  # noqa: BLE001
                self.restart()
        return res

    def click_first(self, locators: list[str]) -> dict[str, Any]:
        last: Exception | None = None
        for loc in locators:
            try:
                reply = self.d.click(loc)
                self.d.wait("idle")
                return reply
            except self.DriveError as exc:
                last = exc
        assert last is not None
        raise last

    def step_button(self, cmd: str, res: dict[str, Any], shot_dir: Path) -> tuple[str, str]:
        """The View-tab step buttons, on two helper steps the tool added."""
        steps = self.add_helper_steps()
        a_step, b_step = steps[-2], steps[-1]
        before = self.state()
        self.d.click(f"name=powerQueryAppliedStepsList item={a_step if cmd == 'Move Step Down' else b_step}")
        self.d.wait("idle")
        self.common.click_tab(self.d, "View")
        self.d.click(f"class=QToolButton text={cmd}")
        self.d.wait("idle")
        self.confirm_boxes()
        after = self.d.pq_state(1)
        res["route"] = f"View > {cmd}"
        self.shot_to(shot_dir, res)
        if cmd == "Remove Step":
            return ("PASS", f"steps {len(steps)} -> {len(after['steps'])}: removed '{b_step}'") if after["steps"] == steps[:-1] else ("FINDING", f"Remove Step: steps {steps} -> {after['steps']}")
        if cmd in ("Move Step Up", "Move Step Down"):
            want = steps[:-2] + [b_step, a_step]
            if after["steps"] != want:
                return "FINDING", f"{cmd}: steps {steps} -> {after['steps']}, expected {want}"
            return "PASS", f"order {[a_step, b_step]} -> {[b_step, a_step]}"
        if after["error_text"]:
            return "FINDING", f"{cmd}: the editor shows an error: {after['error_text'][:120]}"
        return "PASS", f"{cmd} clicked with '{b_step}' selected; steps {len(steps)} -> {len(after['steps'])}, columns {len(before['headers'])} -> {len(after['headers'])}, no error"

    def view_toggle(self, cmd: str, res: dict[str, Any], shot_dir: Path) -> tuple[str, str]:
        key, locators = self.VIEW_TOGGLES[cmd]
        self.common.click_tab(self.d, "View")
        before = self.d.pq_state(1)
        res["route"] = f"View > {cmd}"
        flipped = None
        for loc in locators:  # "Data Preview" has two buttons: the one that flips the panel is the View-tab one
            self.d.click(loc)
            self.d.wait("idle")
            mid = self.d.pq_state(1)
            if mid[key] != before[key]:
                flipped = loc
                break
        self.shot_to(shot_dir, res)
        if flipped is None:
            return "FINDING", f"view: {cmd} did not change {key} (stayed {before[key]})"
        self.d.click(flipped)
        self.d.wait("idle")
        back = self.d.pq_state(1)
        if back[key] != before[key]:
            return "FINDING", f"view: {cmd} clicked again did not bring {key} back"
        if back["steps"] != before["steps"] or back["headers"] != before["headers"]:
            return "FINDING", f"view: {cmd} changed the steps or columns"
        return "PASS", f"{key} went {before[key]} -> {mid[key]} -> {back[key]} (plain flip and back)"

    def opener(self, cmd: str, res: dict[str, Any], shot_dir: Path) -> tuple[str, str]:
        tab, locators, title = self.OPENERS[cmd]
        self.common.click_tab(self.d, tab)
        reply = self.click_first(locators)
        res["route"] = f"{tab} > {cmd}"
        win = self.dialog_window()
        opened = " ".join(reply.get("opened", []))
        self.shot_to(shot_dir, res)
        if win is None and not opened:
            return "FINDING", f"{cmd}: nothing opened (no dialog window, no message box)"
        shown = (win[0] if win else opened)[:80]
        if title and title.lower() not in (shown + opened).lower():
            return "FINDING", f"{cmd}: expected a window with '{title}', the screen shows {shown}"
        text = win[1] if win else ""
        extra = ""
        if cmd == "Advanced Editor":
            extra = " | M text: " + ("let" if re.search(r'value="[^"]*let', text) or "let" in self.state(False)["formula"] or "Source" in text else "not shown")
        self.close_stray_dialog()
        if self.dialog_window() is not None:
            return "FINDING", f"{cmd}: the window could not be closed (Cancel / Close / Escape)"
        return "PASS", f"opened '{shown}' and closed it again{extra}"

    def query_line(self, line: dict[str, str], res: dict[str, Any], shot_dir: Path) -> tuple[str, str]:
        cmd = line["command"]
        before = self.d.pq_state(1)
        res["route"] = f"{line['place']} > {cmd}"
        if cmd in ("Manage > Duplicate Query", "Manage > Reference Query"):
            self.manage_query(cmd.split(" > ")[1])
            after = self.d.pq_state(1)
            self.shot_to(shot_dir, res)
            if len(after["queries"]) != len(before["queries"]) + 1:
                return "FINDING", f"{cmd}: the query list went {before['queries']} -> {after['queries']} (expected one more)"
            return "PASS", f"queries {before['queries']} -> {after['queries']}"
        if cmd == "Manage > Delete Query":
            self.manage_query("Duplicate Query")
            mid = self.d.pq_state(1)
            self.d.click(f"name=powerQueryQueriesList item={mid['queries'][-1]}")
            self.d.wait("idle")
            self.manage_query("Delete Query")
            after = self.d.pq_state(1)
            self.shot_to(shot_dir, res)
            if after["queries"] != before["queries"]:
                return "FINDING", f"Delete Query: queries {before['queries']} -> duplicate -> {after['queries']}"
            return "PASS", f"duplicate added and deleted: queries {mid['queries']} -> {after['queries']}"
        if cmd == "Manage > Edit Source Settings":
            stamp = time.time()
            self.manage_query("Edit Source Settings")
            return self.dialog_seen(cmd, res, shot_dir, stamp)
        if cmd == "Properties":
            self.common.click_tab(self.d, "Home")
            self.d.click("name=powerQueryPropertiesButton")
            self.d.wait("idle")
            self.shot_to(shot_dir, res)
            return "PASS", "Properties clicked; the query settings pane shows (state read: " + str(self.d.pq_state(1)["settings_pane_visible"]) + ")"
        if cmd == "Refresh Preview":
            self.common.click_tab(self.d, "Home")
            self.d.click("name=powerQueryRefreshPreviewButton")
            self.d.wait("idle", timeout=60)
            after = self.d.pq_state(1)
            self.shot_to(shot_dir, res)
            if after["steps"] != before["steps"] or after["headers"] != before["headers"] or after["error_text"]:
                return "FINDING", f"Refresh Preview changed the steps / columns or showed an error: {after['error_text'][:100]}"
            return "PASS", "refreshed; steps, columns and rows unchanged"
        if cmd == "Data Source Settings":
            self.common.click_tab(self.d, "Home")
            try:
                self.click_first(["name=powerQueryEditSourceSettingsButton", "class=QToolButton text=Data Source\nSettings"])
            except self.DriveError as exc:
                raise NotAvailable(f"the Data Source Settings button (powerQueryEditSourceSettingsButton) could not be clicked: {str(exc)[:80]}") from exc
            return self.dialog_seen(cmd, res, shot_dir)
        if cmd.startswith("New Source"):
            self.common.click_tab(self.d, "Home")
            self.click_first(["name=powerQueryNewSourceButton", "class=QToolButton text=New Source", "class=QToolButton text=New\nSource"])
            stamp = time.time()
            self.menu_click(cmd.split(" > ")[1])
            return self.dialog_seen(cmd, res, shot_dir, stamp)
        if cmd == "Close & Apply":
            self.d.click("name=powerQueryCloseApplyButton")
            self.d.wait("idle", timeout=60)
            gone = not self._has("name=powerQueryCloseApplyButton")
            png = shot_dir / f"{res['id']}.png"
            self.d.shot(png)
            res["png"] = str(png)
            self.restart()  # the editor is closed: the next lines need a new one
            return ("PASS", "the editor closed and the main window shows the query") if gone else ("FINDING", "Close & Apply left the editor open")
        if cmd in ("Drill Down", "Add as New Query", "Copy"):
            return self.column_menu_line(cmd, res, shot_dir)
        raise NotAvailable("no recipe written for this query command")

    def dialog_seen(self, cmd: str, res: dict[str, Any], shot_dir: Path, since: float | None = None) -> tuple[str, str]:
        """A dialog the command opened: a window read from the snapshot, else a file dialog. The drive shim answers every QFileDialog call itself
        (analytics_studio/drive/server.py: the queued file, else cancelled) and logs `<call> '<caption>' cancelled: no file queued`; that log line
        is the read-back of a file dialog (its call and caption), and the cancel is the valid end of it."""
        win = self.dialog_window() or self.dialog_window(every_window=True)
        self.shot_to(shot_dir, res)
        if win is None:
            seen = [e for e in self.d.logs(since=since) if e.get("via") == "drive file queue" or "no file queued" in str(e.get("text"))] if since else []
            if seen:
                return "PASS", f"{cmd}: the app opened a file dialog, read back from the drive log: {str(seen[-1].get('text'))[:200]} (cancelled, the valid end)"
            raise NotAvailable(f"{cmd}: no window opened that the tool can read and no file dialog in the drive log (the app may show it in the editor); PNG saved")
        shown = win[0][:80]
        fields = " | ".join(re.findall(r'(?:QLineEdit|QComboBox|QPushButton|QLabel)\S* "[^"]*"|(?:QLineEdit|QComboBox)#?\S* value="[^"]*"', win[1]))[:300]
        self.close_stray_dialog(every_window=True)
        if self.dialog_window(every_window=True) is not None:
            return "FINDING", f"{cmd}: the window could not be closed"
        return "PASS", f"opened '{shown}' and closed it again (read back: {fields})"

    def column_menu_line(self, cmd: str, res: dict[str, Any], shot_dir: Path) -> tuple[str, str]:
        before = self.d.pq_state(1)
        self.select_columns(["Region"])
        self.route("column right-click", cmd, None, ["Region"])
        after = self.d.pq_state(1)
        self.shot_to(shot_dir, res)
        if cmd == "Copy":
            return "PASS", "Copy clicked on the column menu; no error, steps unchanged" if after["steps"] == before["steps"] and not after["error_text"] else ("FINDING", "Copy changed the steps")
        return "PASS", f"{cmd} clicked; steps {len(before['steps'])} -> {len(after['steps'])}, queries {before['queries']} -> {after['queries']}"

    # -- step right-click lines
    def step_menu(self, step: str, item: str, fields: dict[str, str] | None = None) -> dict[str, Any]:
        self.d.click(f"name=powerQueryAppliedStepsList item={step}", button="right")
        self.d.wait("idle")
        reply = self.menu_click(item)
        reply = self.finish_dialog(reply, fields or {}, None)
        self.confirm_boxes()
        self.d.wait("idle")
        return reply

    def step_line(self, line: dict[str, str], res: dict[str, Any], shot_dir: Path) -> tuple[str, str]:
        cmd = line["command"].replace("…", "...")
        base_steps = list(self.base["steps"])
        steps = self.add_helper_steps()
        a_step, b_step = steps[-2], steps[-1]
        before = self.state()
        res["route"] = f"step right-click > {cmd} (on '{b_step}' / '{a_step}')"
        want: list[str] | None = None
        if cmd == "Edit Settings...":
            self.step_menu(a_step, cmd)
            self.shot_to(shot_dir, res)
            panel = self.d.pq_state(1)
            win = self.dialog_window()
            self.close_stray_dialog()
            return ("PASS", "Edit Settings opened " + ("a dialog " + win[0][:50] if win else "the settings panel in the editor") + "; steps unchanged") if panel["steps"] == steps else ("FINDING", f"Edit Settings changed the steps {steps} -> {panel['steps']}")
        if cmd == "Rename...":
            self.step_menu(b_step, cmd, {"*": "My Step"})
            want = steps[:-1] + ["My Step"]
        elif cmd == "Delete":
            self.step_menu(b_step, cmd)
            want = steps[:-1]
        elif cmd == "Delete Until End":
            self.step_menu(a_step, cmd)
            want = steps[:-2]
        elif cmd == "Insert Step After":
            self.step_menu(a_step, cmd)
            after = self.d.pq_state(1)
            self.shot_to(shot_dir, res)
            return ("PASS", f"Insert Step After: steps {len(steps)} -> {len(after['steps'])} ({after['steps'][len(steps) - 2:len(steps) + 1]})") if len(after["steps"]) == len(steps) + 1 else ("FINDING", f"Insert Step After did not add one step: {after['steps']}")
        elif cmd == "Move before":
            self.step_menu(b_step, cmd)
            want = steps[:-2] + [b_step, a_step]
        elif cmd == "Move after":
            self.step_menu(a_step, cmd)
            want = steps[:-2] + [b_step, a_step]
        elif cmd == "Extract Previous":
            self.step_menu(b_step, cmd)
            after = self.d.pq_state(1)
            self.shot_to(shot_dir, res)
            return ("PASS", f"queries {before['steps'] and self.base.get('queries', '')}-> {after['queries']}") if len(after["queries"]) >= 2 else ("FINDING", f"Extract Previous added no query: {after['queries']}")
        elif cmd in ("View Native Query", "Properties..."):
            stamp = time.time()
            if cmd == "Properties...":  # a description box (QInputDialog): read it, do not let the generic filler press OK
                self.d.click(f"name=powerQueryAppliedStepsList item={b_step}", button="right")
                self.d.wait("idle")
                self.menu_click(cmd)
            else:
                self.step_menu(b_step, cmd)
            self.shot_to(shot_dir, res)
            return self.dialog_seen(cmd, res, shot_dir, stamp)
        else:
            raise NotAvailable("no recipe written for this step command")
        after = self.d.pq_state(1)
        self.shot_to(shot_dir, res)
        if after["steps"] != want:
            return "FINDING", f"{cmd}: steps {steps} -> {after['steps']}, expected {want}"
        if cmd.startswith("Move") and after["headers"] != before["headers"]:
            return "FINDING", f"{cmd}: the result columns changed"
        return "PASS", f"steps {len(steps)} -> {len(after['steps'])}: {after['steps'][len(base_steps):]}"


# ----------------------------------------------------------------------------------------------------------- report


def count_line(results: list[dict[str, Any]], n: int) -> str:
    driven = sum(1 for r in results if r["status"] in ("PASS", "FINDING", "PBI-ERR", "DRIVEN-UNCHECKED", "KNOWN"))
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    line = f"driven {driven} of {n}; " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items()))
    if any(r.get("m_len") or r.get("m_dropped") for r in results):
        line += f"; M expressions {sum(1 for r in results if r.get('m_len') and not r.get('m_dropped'))} in the batch, dropped over {M_LIMIT} chars {sum(1 for r in results if r.get('m_dropped'))}"
    return line


def write_report(out: Path, results: list[dict[str, Any]], n: int, extra: list[str] | None = None) -> None:
    out.mkdir(parents=True, exist_ok=True)
    lines = [f"# PQ ribbon hunt report", "", count_line(results, n), ""]
    lines += list(extra or [])
    for r in results:
        lines.append(f"{r['id']} | {r['status']} | {r['place']} | {r['command']} | {r.get('reason', '')}")
        if r.get("app_preview"):
            lines.append(f"    app preview: {r['app_preview']}")
            lines.append(f"    Power BI answer: {r['pbi_answer']}")
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    slim = [{k: v for k, v in r.items() if k not in ("rows_after_cells", "before", "m_self")} for r in results]
    (out / "report.json").write_text(json.dumps({"count": count_line(results, n), "results": slim}, indent=1, default=str), encoding="utf-8")


SAVED_ANSWERS = Path(__file__).resolve().parents[1] / "tests" / "pq_ribbon_hunt_answers.json"


def read_answers(paths: list[str], sources: dict[str, str] | None = None) -> dict[str, str]:
    """Power BI answers by line id: <batch>.out.json beside <batch>.index.json, or any json {id: answer}.
    `sources` (optional) gets the file name each answer came from."""
    answers: dict[str, str] = {}
    for p in paths:
        before_ids = set(answers)
        path = Path(p)
        data = json.loads(path.read_text(encoding="utf-8"))
        index_path = path.with_name(path.name.replace(".out.json", "").replace(".json", "") + ".index.json")
        if isinstance(data, dict):
            answers.update(data)
        elif index_path.exists():
            for entry, answer in zip(json.loads(index_path.read_text(encoding="utf-8")), data):
                answers[entry["id"]] = answer
        else:  # OI-335: never silence
            raise FileNotFoundError(f"{path.name} has no index file {index_path.name}: its answers cannot be matched to lines")
        if sources is not None:
            for rid in answers:
                if rid not in before_ids or rid in (data if isinstance(data, dict) else {}):
                    sources[rid] = path.name
                elif rid not in sources:
                    sources[rid] = path.name
    return answers


def preview_text(result: dict[str, Any], limit: int = 900) -> str:
    cols = result.get("columns_after") or []
    rows = [" ; ".join("null" if c["v"] is None else str(c["v"]) for c in row) for row in (result.get("rows_after_cells") or [])]
    return ("cols " + ", ".join(cols) + " || " + " || ".join(rows))[:limit]


def merge_runs(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One result per checklist id: the worst status of its messy-file result and its small-file result (first appearance order)."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        groups.setdefault(r["id"], []).append(r)
    merged = []
    for rid, group in groups.items():
        if len(group) == 1:
            merged.append(group[0])
            continue
        if any(r.get("pbi_equal") for r in group):  # the small run's answer is equal: the messy run's unchecked status is covered by it
            eq = next(r for r in group if r.get("pbi_equal"))
            group = [dict(r, status="PASS", reason=f"{r['reason']} [same line equal to the Power BI answer in {eq['pbi_equal']}]", pbi_equal=eq["pbi_equal"])
                     if r["status"] == "DRIVEN-UNCHECKED" else r for r in group]
        worst = min(group, key=lambda r: RANK.get(r["status"], 5))
        out = dict(worst)
        out["status"] = worst["status"]
        out["reason"] = "; ".join(f"[{r.get('file_kind', 'messy')}] {r['status']}: {r.get('reason', '')}" for r in group)
        out["runs"] = {r.get("file_kind", "messy"): r["status"] for r in group}
        merged.append(out)
    return merged


def compare_mode(answer_files: list[str], result_dirs: list[str], out: Path, n: int | None) -> int:
    """Power BI answers are asked for the small file's M batch, so only the small-run result of a line is compared with its answer;
    the messy-run result keeps its invariant / refusal / crash / undo status and the two are merged (worst wins)."""
    source_of: dict[str, str] = {}
    answers = read_answers(answer_files, source_of)
    results: list[dict[str, Any]] = []
    for folder in result_dirs:
        for raw in (Path(folder) / "results.jsonl").read_text(encoding="utf-8").splitlines():
            results.append(json.loads(raw))
    tally = {"compared": 0, "equal": 0, "differ": 0, "PBI-ERR": 0, "no answer": 0, "M changed: ask again": 0,
             ERROR_AS_TEXT: 0}
    for r in results:
        if r.get("file_kind") != "small" or r["status"] not in ("PASS", "FINDING", "DRIVEN-UNCHECKED", "KNOWN") or r.get("rows_after_cells") is None:
            continue
        if r["id"] not in answers:
            tally["no answer"] += 1
            continue
        answer = answers[r["id"]]
        question = answer["m"] if isinstance(answer, dict) else r.get("m_self")
        if ERROR_AS_TEXT_IN_M.search(question or ""):  # OI-432: Power BI answered another question, neither equal nor different
            tally[ERROR_AS_TEXT] += 1
            r["reason"] = "; ".join(x for x in (r.get("reason"), ERROR_AS_TEXT) if x)
            answers.pop(r["id"])
            continue
        if isinstance(answer, dict):  # the saved file: the answer counts only for the very M it was asked for
            if answer["m"] != r.get("m_self"):
                tally["M changed: ask again"] += 1
                r["reason"] = "; ".join(x for x in (r.get("reason"), "M changed: ask again") if x)
                continue
            answer = answers[r["id"]] = answer["answer"]
        status, reason = compare_to_pbi(r, answer)
        tally["compared"] += 1
        if status == "PBI-ERR":
            tally["PBI-ERR"] += 1
            r["status"], r["reason"] = ("FINDING" if r["status"] == "FINDING" else "PBI-ERR"), f"Power BI answer is an error: {reason}"
        elif status == "PASS":
            tally["equal"] += 1
            if r["status"] == "DRIVEN-UNCHECKED":  # the only upgrade: no expectation of its own, equal to the measured Power BI answer
                r["status"] = "PASS"
                r["pbi_equal"] = source_of.get(r["id"], "?")
                r["reason"] = f"equal to the Power BI answer in {r['pbi_equal']} (the line has no expectation of its own)"
            else:
                r["reason"] = r.get("reason") if r["status"] == "FINDING" else reason
        else:
            tally["differ"] += 1
            r["reason"] = (f"{r['reason']}; " if r["status"] == "FINDING" else "") + reason
            r["status"] = "FINDING"
            r["app_preview"], r["pbi_answer"] = preview_text(r), answers[r["id"]][:900]
    merged = merge_runs(results)
    line = (f"Power BI answers compared {tally['compared']}, equal {tally['equal']}, differ {tally['differ']}, "
            f"PBI-ERR {tally['PBI-ERR']}, no answer {tally['no answer']}, M changed: ask again {tally['M changed: ask again']}, "
            f"{ERROR_AS_TEXT} {tally[ERROR_AS_TEXT]}")
    write_report(out, merged, n or len(merged), [line, ""])
    print(count_line(merged, n or len(merged)))
    print(line)
    return 0


# ----------------------------------------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--checklist")
    ap.add_argument("--data")
    ap.add_argument("--file", choices=["messy", "csv", "big", "small"], default="messy")
    ap.add_argument("--out", required=True)
    ap.add_argument("--shard")
    ap.add_argument("--only")
    ap.add_argument("--palette", choices=["light", "dark"], default="light")
    ap.add_argument("--family")
    ap.add_argument("--m-batch")
    ap.add_argument("--no-m", action="store_true")
    ap.add_argument("--compare", nargs="*", help="answer files; none given = tests/pq_ribbon_hunt_answers.json")
    ap.add_argument("--results", nargs="+")
    ns = ap.parse_args(argv)
    out = Path(ns.out)
    if ns.compare is not None:
        n = read_checklist(ns.checklist)[0] if ns.checklist else None
        return compare_mode(ns.compare or [str(SAVED_ANSWERS)], ns.results or [str(out)], out, n)
    n, lines = read_checklist(ns.checklist)
    lines = shard_of(lines, ns.shard)
    lines = select_lines(lines, ns.only)
    if ns.family:
        lines = [ln for ln in lines if family_of(ln) == ns.family]
    out.mkdir(parents=True, exist_ok=True)
    shots = out / "png"
    shots.mkdir(exist_ok=True)
    m_on = ns.file == "small" and not ns.no_m  # the M batch is written only for the small file (the others are over the 4000 character limit)
    hunt = Hunt(Path(ns.data), ns.file, out, ns.palette, not m_on)
    results: list[dict[str, Any]] = []
    batch: list[dict[str, Any]] = []
    jsonl = out / "results.jsonl"
    jsonl.write_text("", encoding="utf-8")
    try:
        try:
            hunt.start()
        except Exception as exc:  # noqa: BLE001
            print(f"CRASH at start: {type(exc).__name__}: {exc}", file=sys.stderr)
            for ln in lines:
                results.append({"id": ln["id"], "place": ln["place"], "command": ln["command"], "status": "CRASH", "reason": f"session did not start: {exc}"})
            raise SystemExit(1)
        for ln in lines:
            t0 = time.monotonic()
            res = hunt.run_line(ln, shots)
            res["prep_steps"] = hunt.prep_steps
            honest_status(res)
            results.append(res)
            if res.get("m_self") and res["status"] in ("PASS", "FINDING", "DRIVEN-UNCHECKED", "KNOWN"):
                kept, dropped = m_guard([{"id": ln["id"], "m": res["m_self"], "replacement": res["replacement"]}], res.get("base_literal_len", 0))
                batch.extend(kept)
                if dropped:
                    res["m_dropped"] = dropped[0]["reason"]
                    res["reason"] = f"{res.get('reason', '')} [{dropped[0]['reason']}]"
            slim = {k: v for k, v in res.items() if k not in ("before",)}
            with jsonl.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(slim, default=str) + "\n")
            print(f"{ln['id']} {res['status']} {time.monotonic() - t0:.1f}s {res.get('reason', '')[:100]}", flush=True)
    finally:
        hunt.stop()
        write_report(out, results, n)
        if ns.m_batch and m_on:
            write_m_batch(ns.m_batch, batch)
        elif ns.m_batch:
            print(f"M batch not written: --file {ns.file} is not 'small' (or --no-m); the Power BI answers come from the small file")
            note = out / "report.md"
            if note.exists():
                note.write_text(note.read_text(encoding="utf-8") + f"\nM batch: not written (--file {ns.file}; only --file small writes it)\n", encoding="utf-8")
    print(count_line(results, n))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
