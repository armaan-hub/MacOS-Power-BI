"""UX20.A4 OI-418: tools/dax_ask.py against a fake guest; nothing here reaches Power BI."""

from __future__ import annotations

import subprocess

import pytest

from tools import dax_ask
from tools import dax_oracle_diff as d
from tests.test_ux19_a2_dax_ask import ITEMS, TWO, FakeGuest, answers, battery


class Guest(FakeGuest):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.drop_reply = "DROPPED"
        self.empty = 0  # how many create replies come back empty
        self.creates = 0

    def __call__(self, script: str) -> str:
        if '"delete"' in script:
            super().__call__(script)
            return self.drop_reply
        if "createOrReplace" in script:
            self.creates += 1
            if self.empty:
                self.empty -= 1
                return "\n"
        return super().__call__(script)


@pytest.fixture
def fake(monkeypatch):
    guest = Guest()
    monkeypatch.setattr(d, "guest", guest)
    monkeypatch.setattr(d, "guest_lock", guest.lock)
    monkeypatch.setattr(dax_ask, "vm_running", lambda: True)
    return guest


def test_a_failed_drop_exits_non_zero_and_names_the_table(tmp_path, fake, capsys):
    fake.drop_reply = "DROP_ERR no"
    out = tmp_path / "out.json"
    code = dax_ask.main([str(battery(tmp_path, ITEMS, {"t": TWO})), "--out", str(out)])
    assert code != 0
    assert "table 'Facts'" in capsys.readouterr().out
    assert len(answers(out)) == 2  # the answers of the asked group are kept; no further group is asked


def test_a_saved_folder_reached_through_the_data_volume_is_refused(tmp_path):
    real = str((dax_ask.ROOT / "tests" / "ux20_new.json").resolve())
    other = dax_ask.Path("/System/Volumes/Data" + real)
    with pytest.raises(dax_ask.AskError, match="must not be under"):
        dax_ask.check_out(other)


@pytest.mark.parametrize("name,found", [("Windows 11", True), ("Old Windows 11", False)])
def test_the_vm_name_must_be_equal(monkeypatch, name, found):
    listing = "UUID STATUS IP_ADDR NAME\n{1234}  running      10.0.0.2        " + name + "\n"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, listing, ""))
    assert dax_ask.vm_running() is found


def test_one_empty_reply_is_retried(tmp_path, fake):
    fake.empty = 1
    out = tmp_path / "out.json"
    assert dax_ask.main([str(battery(tmp_path, ITEMS, {"t": TWO})), "--out", str(out)]) == 0
    assert len(answers(out)) == 3


def test_two_empty_replies_fail_with_the_raw_reply(tmp_path, fake, capsys):
    fake.empty = 2
    assert dax_ask.main([str(battery(tmp_path, ITEMS, {"t": TWO})), "--out", str(tmp_path / "out.json")]) == 1
    assert fake.creates == 2
    assert "empty reply twice: '\\n'" in capsys.readouterr().out
    assert d.guest is fake, "the guest call is put back"
