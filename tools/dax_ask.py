"""Ask Power BI (headless, Parallels guest) DAX expressions that bring their own Facts rows, and compare with the app.

    PYTHONPATH=. python tools/dax_ask.py <input.json> --out <answers.json> [--dry]

Input: {"facts_tables": {name: rows}, "items": [{"id", "expr", "facts"?}]}; a row is four text cells
(Sales, Quantity, Region, Note; "" = blank); no "facts" = the default Facts table of tools/dax_oracle_diff.py.
The scratch table `Facts` is made in the unsaved model and dropped again; a model that already has a table
`Facts` is left alone. No saved answer is changed; answers go to --out only. Exit code 3 = the VM is not running.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import json
import os
import subprocess
import sys
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import dax_oracle_diff as d  # noqa: E402

MARK = "tools/dax_ask.py"
STATUSES = ("match", "gap-reject", "DIFF")
EXIT_VM_OFF = 3


class AskError(Exception):
    """Something that stops the run before (more) is sent; the text says what."""


def vm_running() -> bool:
    try:
        out = subprocess.run(["prlctl", "list", "-a"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    rows = (line.split(None, 3) for line in out.splitlines())  # uuid, status, address, name
    return any(len(row) == 4 and row[1] == "running" and row[3].strip() == d.VM for row in rows)


def _number(cell: str) -> str:
    try:
        if Decimal(cell).is_finite():
            return cell
    except InvalidOperation:
        pass
    raise AskError(f"Sales and Quantity cells must be numbers or empty, got {cell!r}")


def _text(cell: str) -> str:
    return '"' + cell.replace('"', '""') + '"'


def _row_dax(row: list[str]) -> str:
    if len(row) != len(d.HEADERS) or not all(isinstance(cell, str) for cell in row):
        raise AskError(f"a Facts row is {len(d.HEADERS)} text cells, got {row!r}")
    sales, quantity, region, note = row
    cells = (
        "IF(TRUE(),BLANK(),0.0)" if sales == "" else _number(sales),
        "IF(TRUE(),BLANK(),0)" if quantity == "" else _number(quantity),
        'IF(TRUE(),BLANK(),"x")' if region == "" else _text(region),
        'IF(TRUE(),BLANK(),"x")' if note == "" else _text(note),
    )
    return "ROW(" + ",".join(f'"{name}",{cell}' for name, cell in zip(d.HEADERS, cells)) + ")"


def facts_dax(rows: list) -> str:
    parts = [_row_dax(row) for row in rows]
    if not parts:
        return "FILTER(" + _row_dax(["", "", "", ""]) + ",FALSE())"
    return parts[0] if len(parts) == 1 else "UNION(" + ",".join(parts) + ")"  # UNION needs two tables


def load_items(path: Path) -> list[dict]:
    """The battery as [{id, expr, facts, rows}]; `rows` is None for the default Facts table."""
    battery = json.loads(path.read_text(encoding="utf-8"))
    tables = battery.get("facts_tables") or {}
    items, seen = [], set()
    for raw in battery["items"]:
        name = raw.get("facts")
        if name is not None and name not in tables:
            raise AskError(f"item {raw['id']!r} names a facts table {name!r} that the file does not have")
        if raw["id"] in seen:
            raise AskError(f"id {raw['id']!r} is used twice")
        seen.add(raw["id"])
        rows = None if name is None else tables[name]
        if rows is not None:
            facts_dax(rows)  # a bad row is refused before anything is sent
        items.append({"id": raw["id"], "expr": raw["expr"], "facts": name, "rows": rows})
    return items


def _real(path: Path) -> str:
    """The path without links and without the data volume's prefix (the same files), lower case as the disk compares."""
    real = os.path.realpath(path)
    return real.removeprefix("/System/Volumes/Data").lower()


def check_out(path: Path) -> list[dict]:
    """The answers already in `path` (none when it does not exist). Refuses saved-answer folders and foreign files."""
    for folder in (ROOT / "tools" / "parity", ROOT / "tests"):
        # compared without case: the Mac's disk takes Tests/ for tests/
        if (_real(path) + os.sep).startswith(_real(folder) + os.sep):
            raise AskError(f"--out must not be under {folder.relative_to(ROOT)}/")
    if not path.exists():
        return []
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved["tool"] == MARK:
            return saved["answers"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    raise AskError(f"{path} exists and is not an earlier output of this tool")


def save(path: Path, answers: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as handle:
        json.dump({"tool": MARK, "answers": answers}, handle, indent=1)
    os.replace(handle.name, path)


def model_tables(port: str) -> list[str]:
    """The table names of the open model (a read-only DMV query)."""
    script = d.PS_HEAD.replace("__PORT__", port) + (
        "\ntry{ $cmd=$c.CreateCommand(); $cmd.CommandText='SELECT [Name] FROM $SYSTEM.TMSCHEMA_TABLES'; $r=$cmd.ExecuteReader()\n"
        "while($r.Read()){ 'T|' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes([string]$r.GetValue(0))) }\n"
        "$r.Close(); 'TABLES_OK' }catch{ 'TABLES_ERR '+$_.Exception.Message }\n$c.Close()"
    )
    lines = d.guest(script).splitlines()
    if "TABLES_OK" not in [line.strip() for line in lines]:
        raise AskError("could not read the table names of the open model: " + " ".join(lines)[:300])
    return [base64.b64decode(line[2:].strip()).decode("utf-8") for line in lines if line.startswith("T|")]


def answer(item: dict, theirs: str) -> dict:
    ours = d.local(item["expr"], d.ROWS if item["rows"] is None else item["rows"])
    both_reject = theirs.startswith("ERR") and ours.startswith("LOCAL-REJECT")
    if d.same(theirs, ours) or both_reject:
        status = "match"
    elif ours.startswith("LOCAL-REJECT") and not theirs.startswith("ERR"):
        status = "gap-reject"
    else:
        status = "DIFF"
    return {**item, "powerbi": theirs, "local": ours, "status": status}


@contextlib.contextmanager
def _retry_empty_reply():
    """A guest call that answers nothing is sent once more, then stops the run with the raw reply."""
    guest = d.guest

    def call(script: str) -> str:
        reply = guest(script)
        if not reply.strip():
            reply = guest(script)
        if not reply.strip():
            raise AskError(f"the guest sent an empty reply twice: {reply!r}")
        return reply

    d.guest = call
    try:
        yield
    finally:
        d.guest = guest


def ask_group(rows: list | None, items: list[dict], port: list[str]) -> tuple[list[str], bool]:
    """One create / ask / drop under one lock: (answers, the scratch table is gone). `port` caches the engine's port."""
    with d.guest_lock():
        if not port:
            port.append(d.port())
        with _retry_empty_reply():
            if any(name.lower() == "facts" for name in model_tables(port[0])):
                raise AskError("the open model already has a table 'Facts'; nothing was changed. "
                               "Open a project without it (or remove it) and run again.")
            default_dax = d.FACTS_DAX
            if rows is not None:
                d.FACTS_DAX = facts_dax(rows)
            dropped = False
            try:
                try:
                    d.ensure_facts(port[0])
                    theirs = d.power_bi([item["expr"] for item in items], port[0])
                finally:
                    try:
                        dropped = d.drop_facts(port[0])
                    finally:
                        if not dropped:
                            print("FAILED: the scratch table 'Facts' is still in the open Power BI model; remove it.")
            finally:
                d.FACTS_DAX = default_dax
            return theirs, dropped


def run(items: list[dict], out: Path, dry: bool) -> int:
    saved = check_out(out)
    by_id = {entry["id"]: entry for entry in saved}
    groups: dict = {}
    for item in items:
        earlier = by_id.get(item["id"])
        if earlier is None:
            groups.setdefault(item["facts"], []).append(item)
        elif (earlier["expr"], earlier["rows"]) != (item["expr"], item["rows"]):
            raise AskError(f"{out} has an answer for id {item['id']!r} to another expression or other rows")
    asked = sum(len(group) for group in groups.values())
    if dry:
        for name, group in groups.items():
            rows = d.ROWS if group[0]["rows"] is None else group[0]["rows"]
            print(f"would ask facts {name or '(default)'}: {len(rows)} rows, {len(group)} expressions: "
                  + ", ".join(str(item["id"]) for item in group))
        print(f"dry run: {asked} to ask, {len(items) - asked} already answered, nothing sent")
        return 0
    if asked and not vm_running():
        print(f"VM '{d.VM}' is not running: nothing sent")
        return EXIT_VM_OFF
    order = {item["id"]: index for index, item in enumerate(items)}
    port: list[str] = []
    for name, group in groups.items():
        theirs, dropped = ask_group(group[0]["rows"], group, port)
        saved += [answer(item, text) for item, text in zip(group, theirs, strict=True)]
        saved.sort(key=lambda entry: order.get(entry["id"], len(order)))
        save(out, saved)
        print(f"facts {name or '(default)'}: {len(group)} asked", flush=True)
        if not dropped:
            return 1
    counts = ", ".join(f"{status} {sum(entry['status'] == status for entry in saved)}" for status in STATUSES)
    errors = sum(entry["powerbi"].startswith("ERR") for entry in saved)
    print(f"asked {asked}, answered {len(saved)}, ERR {errors}, {counts}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("input", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dry", action="store_true")
    args = parser.parse_args(argv)
    try:
        return run(load_items(args.input), args.out, args.dry)
    except AskError as error:
        print(f"STOPPED: {error}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
