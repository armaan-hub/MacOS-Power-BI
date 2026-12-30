"""OI-738 / OI-687: split a list of test files into runs that fit their time limit.

    python3 tools/split_test_list.py tests/test_a.py tests/test_b.py ...   (prints one run per line)

Times are the measured seconds of tests/slow_tests.txt (a file's listed tests added up), --default for a file that is not
listed (a guess). Each run adds up to at most --limit seconds as if run by one worker; the two path files run alone."""
from __future__ import annotations

import argparse
from pathlib import Path

OWN_RUN = ("tests/test_ux26_a1_path_chart.py", "tests/test_ux26_b1_path_import.py")


def read_times(text: str) -> dict[str, float]:
    rows = [line.split("|") for line in text.splitlines() if line.strip() and not line.startswith("#")]
    return {row[0].strip(): float(row[1]) for row in rows}


def split(files: list[str], times: dict[str, float], limit: float = 600.0, default: float = 10.0) -> list[list[str]]:
    def cost(name: str) -> float:
        return sum(s for key, s in times.items() if key.split("::")[0] == name) or default

    runs: list[tuple[float, list[str]]] = []
    for name in sorted((f for f in files if f not in OWN_RUN), key=cost, reverse=True):
        for index, (total, run) in enumerate(runs):
            if total + cost(name) <= limit:
                runs[index] = (total + cost(name), [*run, name])
                break
        else:
            runs.append((cost(name), [name]))  # a file over the limit on its own still gets a run
    return [run for _, run in runs] + [[name] for name in OWN_RUN if name in files]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+")
    parser.add_argument("--limit", type=float, default=600.0)
    parser.add_argument("--default", type=float, default=10.0)
    args = parser.parse_args()
    listed = Path(__file__).resolve().parents[1] / "tests" / "slow_tests.txt"
    for run in split(args.files, read_times(listed.read_text(encoding="utf-8")), args.limit, args.default):
        print(" ".join(run))


if __name__ == "__main__":
    main()
