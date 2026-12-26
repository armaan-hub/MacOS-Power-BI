"""Add saved Power BI answers to tests/pq_ribbon_hunt_answers.json: {line id: {"m": M asked, "answer": text}}.

    python3 tools/pq_ribbon_hunt_save_answers.py BATCH.json...

Each BATCH.json is a --m-batch file with BATCH.index.json and BATCH.out.json beside it. Ids are only added: an id already
in the file keeps its answer."""

import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "tests" / "pq_ribbon_hunt_answers.json"


def main(argv: list[str]) -> int:
    saved = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    before = len(saved)
    for name in argv:
        batch = Path(name)
        asked = json.loads(batch.read_text(encoding="utf-8"))
        index = json.loads(batch.with_suffix(".index.json").read_text(encoding="utf-8"))
        answers = json.loads(batch.with_suffix(".out.json").read_text(encoding="utf-8"))
        for entry, m, answer in zip(index, asked, answers, strict=True):
            saved.setdefault(entry["id"], {"m": m, "answer": answer})
    OUT.write_text(json.dumps(saved, indent=0, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{len(saved) - before} ids added, {len(saved)} saved")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
