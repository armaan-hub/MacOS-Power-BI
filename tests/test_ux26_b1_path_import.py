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
    elif step == "group":
        read = [target, "Num"]
        sums: dict = {}
        for row in rows:
            sums[row[target]] = sums.get(row[target], 0) + row["Num"]
        rows = [{target: k, "Total": v} for k, v in sums.items()]
        names = [target, "Total"]
        types["Total"] = "whole_number"
    elif step == "append":
        read = []
        extra = table(_APPEND, kind)
        if kind == "folder":
            for row in extra:
                row["Source.Name"] = "c.csv"
        rows = rows + extra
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
            "rows": [[row[name] for name in names] for row in rows], "key": key, "read": read}
