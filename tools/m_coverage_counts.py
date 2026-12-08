"""Print the Power Query library coverage counts (the status-page numbers).

Usage: PYTHONPATH=. python tools/m_coverage_counts.py

Every library name in PBI_LIBRARY_NAMES falls in exactly one bucket: implemented, refused on purpose, needs a live
data source (the engine refuses it with the live-source text), or another gap (generic "not built yet" text).
"""

from __future__ import annotations

from analytics_studio.m_engine.live_source_names import (
    live_source_count,
    local_runtime_count,
    needs_live_source,
    needs_local_runtime,
)
from analytics_studio.m_engine.pbi_library_names import PBI_LIBRARY_NAMES
from analytics_studio.m_engine.refused_fns import is_refused
from analytics_studio.m_engine.stdlib import GLOBALS


def coverage_counts() -> dict[str, int]:
    implemented = refused = live = local = other = 0
    for name in PBI_LIBRARY_NAMES:
        if name in GLOBALS and not is_refused(name):
            implemented += 1
        elif name in GLOBALS:
            refused += 1
        elif needs_live_source(name):
            live += 1
        elif needs_local_runtime(name):
            local += 1
        else:
            other += 1
    assert live == live_source_count() and local == local_runtime_count(), "every refused-kind name must be unbound"
    return {"library names": len(PBI_LIBRARY_NAMES), "implemented": implemented, "refused on purpose": refused,
            "needs live data source": live, "needs local runtime or driver": local,
            "other gaps (not built yet)": other}


def main() -> None:
    for label, count in coverage_counts().items():
        print(f"{label}: {count}")


if __name__ == "__main__":
    main()
