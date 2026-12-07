"""tools/dax_oracle_diff.py port(): the Power BI engine port with a faked guest() (no Power BI, no VM).

Get-NetTCPConnection returns nothing in the guest sometimes; port() retries it and then reads netstat -ano for the
oldest msmdsrv PID. Only the guest() calls are faked here.
"""
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import dax_oracle_diff as dax  # noqa: E402

NETSTAT = (
    "  TCP    127.0.0.1:50111        0.0.0.0:0              LISTENING       4321\n"
    "  TCP    127.0.0.1:50222        0.0.0.0:0              LISTENING       9876\n"
)


def _fake_guest(monkeypatch, replies: list) -> list:
    """Each guest() call returns the next reply; the scripts sent are recorded and returned."""
    sent: list = []

    def fake(script: str) -> str:
        sent.append(script)
        return replies.pop(0)

    monkeypatch.setattr(dax, "guest", fake)
    return sent


def test_first_try_returns_the_port_as_text(monkeypatch) -> None:
    sent = _fake_guest(monkeypatch, ["50111\n"])
    assert dax.port() == "50111"
    assert len(sent) == 1


def test_retries_then_reads_netstat_for_the_oldest_pid(monkeypatch) -> None:
    sent = _fake_guest(monkeypatch, ["", "\n", "", "4321\n", NETSTAT])
    assert dax.port() == "50111"
    assert len(sent) == 5
    assert sent[3] == dax._OLDEST_MSMDSRV_PID_PS
    assert sent[4] == "netstat -ano"


def test_netstat_match_is_for_the_pid_not_a_prefix(monkeypatch) -> None:
    # PID 987 must not match the line for PID 9876
    _fake_guest(monkeypatch, ["", "", "", "987\n", NETSTAT])
    with pytest.raises(SystemExit):
        dax.port()


def test_no_pid_is_an_explicit_stop(monkeypatch) -> None:
    _fake_guest(monkeypatch, ["", "", "", ""])
    with pytest.raises(SystemExit):
        dax.port()
