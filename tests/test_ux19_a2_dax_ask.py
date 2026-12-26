"""tools/dax_ask.py against a fake guest: nothing here reaches Power BI."""
from __future__ import annotations

import base64
import contextlib
import json
import re

import pytest

from tools import dax_ask
from tools import dax_oracle_diff as d

NBSP, IDEOGRAPHIC = "\u00a0", "\u3000"


class FakeGuest:
    """Answers the PowerShell scripts of the tool: table names, create, ask, drop."""

    def __init__(self, tables=(), fail_ask=False):
        self.tables = list(tables)
        self.fail_ask = fail_ask
        self.log: list[str] = []
        self.locks = 0
        self.depth = 0
        self.created: list[str] = []  # the DAX of every Facts table made
        self.asked: list[list[str]] = []

    @contextlib.contextmanager
    def lock(self):
        if self.depth == 0:
            self.locks += 1
        self.depth += 1
        try:
            yield
        finally:
            self.depth -= 1

    def __call__(self, script: str) -> str:
        assert self.depth, "guest call outside the lock"
        if "Get-NetTCPConnection" in script:
            return "1234"
        if "TMSCHEMA_TABLES" in script:
            self.log.append("tables")
            return "\n".join(["T|" + base64.b64encode(t.encode()).decode() for t in self.tables] + ["TABLES_OK"])
        if "createOrReplace" in script:
            self.log.append("create")
            tmsl = script.split("$t=@'\n")[1].split("\n'@")[0]
            self.created.append(json.loads(tmsl)["createOrReplace"]["table"]["partitions"][0]["source"]["expression"])
            return "FACTS_OK"
        if '"delete"' in script:
            self.log.append("drop")
            return "DROPPED"
        payload = re.search(r"FromBase64String\('([^']*)'\)", script).group(1)
        expressions = json.loads(base64.b64decode(payload))
        self.log.append("ask")
        if self.fail_ask:
            raise RuntimeError("guest died")
        self.asked.append(expressions)
        # the answer is the expression's text, so order and unchanged text are visible
        return "\n".join("R|" + base64.b64encode(e.encode()).decode() for e in expressions)


@pytest.fixture
def fake(monkeypatch):
    guest = FakeGuest()
    monkeypatch.setattr(d, "guest", guest)
    monkeypatch.setattr(d, "guest_lock", guest.lock)
    monkeypatch.setattr(dax_ask, "vm_running", lambda: True)
    return guest


def battery(tmp_path, items, tables=None):
    path = tmp_path / "in.json"
    path.write_text(json.dumps({"facts_tables": tables or {}, "items": items}), encoding="utf-8")
    return path


TWO = [["1", "2", "East", "a"], ["3", "4", "West", "b"]]
ITEMS = [{"id": "a", "expr": "1", "facts": "t"}, {"id": "b", "expr": "2"}, {"id": "c", "expr": "3", "facts": "t"}]


def answers(path):
    return json.loads(path.read_text(encoding="utf-8"))["answers"]


def test_groups_order_and_one_lock_per_group(tmp_path, fake, capsys):
    out = tmp_path / "out.json"
    assert dax_ask.main([str(battery(tmp_path, ITEMS, {"t": TWO})), "--out", str(out)]) == 0
    assert fake.asked == [["1", "3"], ["2"]]
    assert fake.locks == 2
    assert fake.log == ["tables", "create", "ask", "drop"] * 2
    assert [(a["id"], a["powerbi"], a["status"]) for a in answers(out)] == [
        ("a", "1", "match"), ("b", "2", "match"), ("c", "3", "match")]
    assert fake.created[1] == d.FACTS_DAX  # the default table is the one of dax_oracle_diff, and it is put back
    assert "asked 3, answered 3, ERR 0, match 3, gap-reject 0, DIFF 0" in capsys.readouterr().out


def test_blank_cells_and_odd_text(tmp_path, fake):
    text = f'a{NBSP}b{IDEOGRAPHIC}"c"'
    rows = [["", "", "", ""], ["1.5", "2", text, "it's"]]
    expr = f'"{NBSP}{IDEOGRAPHIC}"'
    out = tmp_path / "out.json"
    assert dax_ask.main([str(battery(tmp_path, [{"id": 1, "expr": expr, "facts": "t"}], {"t": rows})), "--out", str(out)]) == 0
    assert fake.created[0] == (
        'UNION(ROW("Sales",IF(TRUE(),BLANK(),0.0),"Quantity",IF(TRUE(),BLANK(),0),"Region",IF(TRUE(),BLANK(),"x"),'
        f'"Note",IF(TRUE(),BLANK(),"x")),ROW("Sales",1.5,"Quantity",2,"Region","a{NBSP}b{IDEOGRAPHIC}""c""","Note","it\'s"))')
    assert fake.asked == [[expr]]
    assert answers(out)[0]["powerbi"] == expr


def test_one_row_and_no_row_tables():
    assert dax_ask.facts_dax(TWO[:1]).startswith('ROW("Sales",1,')
    assert dax_ask.facts_dax([]).startswith("FILTER(ROW(")


def test_drop_after_an_error_keeps_earlier_groups(tmp_path, fake):
    out = tmp_path / "out.json"
    source = battery(tmp_path, ITEMS, {"t": TWO})
    original = d.FACTS_DAX
    fake.fail_ask = True
    with pytest.raises(RuntimeError):
        dax_ask.main([str(source), "--out", str(out)])
    assert fake.log == ["tables", "create", "ask", "drop"]
    assert d.FACTS_DAX == original and not out.exists()


@pytest.mark.parametrize("name", ["Facts", "FACTS"])
def test_existing_facts_table_stops(tmp_path, fake, capsys, name):
    fake.tables = ["Other", name]
    out = tmp_path / "out.json"
    assert dax_ask.main([str(battery(tmp_path, ITEMS, {"t": TWO})), "--out", str(out)]) == 1
    assert fake.log == ["tables"] and not out.exists()
    assert "already has a table 'Facts'" in capsys.readouterr().out


def test_resume_asks_only_unanswered(tmp_path, fake):
    out = tmp_path / "out.json"
    dax_ask.main([str(battery(tmp_path, ITEMS[:2], {"t": TWO})), "--out", str(out)])
    fake.asked.clear()
    assert dax_ask.main([str(battery(tmp_path, ITEMS, {"t": TWO})), "--out", str(out)]) == 0
    assert fake.asked == [["3"]]
    assert [a["id"] for a in answers(out)] == ["a", "b", "c"]
    fake.asked.clear()
    changed = [{"id": "a", "expr": "9", "facts": "t"}]
    assert dax_ask.main([str(battery(tmp_path, changed, {"t": TWO})), "--out", str(out)]) == 1
    assert fake.asked == []


def test_refused_output_paths(tmp_path, fake):
    source = battery(tmp_path, ITEMS, {"t": TWO})
    for folder in ("tools/parity", "tests", "Tests"):
        target = dax_ask.ROOT / folder / "ux19_a2_never_written.json"
        assert dax_ask.main([str(source), "--out", str(target)]) == 1
        assert not target.exists()
    foreign = tmp_path / "foreign.json"
    foreign.write_text("[1]", encoding="utf-8")
    assert dax_ask.main([str(source), "--out", str(foreign)]) == 1
    assert foreign.read_text(encoding="utf-8") == "[1]"
    assert fake.log == []


def test_vm_off_and_dry_send_nothing(tmp_path, fake, monkeypatch):
    source = battery(tmp_path, ITEMS, {"t": TWO})
    out = tmp_path / "out.json"
    assert dax_ask.main([str(source), "--out", str(out), "--dry"]) == 0
    monkeypatch.setattr(dax_ask, "vm_running", lambda: False)
    assert dax_ask.main([str(source), "--out", str(out)]) == 3
    assert fake.log == [] and not out.exists()


def test_bad_rows_are_refused_before_anything_is_sent(tmp_path, fake):
    for rows in ([["x", "1", "a", "b"]], [["1", "2", "a"]]):
        source = battery(tmp_path, [{"id": 1, "expr": "1", "facts": "t"}], {"t": rows})
        assert dax_ask.main([str(source), "--out", str(tmp_path / "o.json")]) == 1
    assert fake.log == []
