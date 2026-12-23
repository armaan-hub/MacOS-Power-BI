"""UX13.1: what the sweep tools say about themselves is what they do (OI-212 b, OI-104, OI-115)."""

from __future__ import annotations

import inspect
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))


def test_store_sweep_doc_names_both_reasons_for_exit_1():
    import store_sweep

    doc = " ".join((store_sweep.__doc__ or "").split())
    source = inspect.getsource(store_sweep)
    # the code exits 1 on a CRASH and on a newly refused case ...
    assert 'return 1 if counts["CRASH"] or newly else 0' in source
    # ... and the docstring says both (it said "exit 1 only on a CRASH")
    assert "only on a CRASH" not in doc
    assert "EXPECTED_REFUSED" in doc and "NEWLY REFUSED" in doc
