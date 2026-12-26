"""Parity gate: everything already compared with Power BI Desktop is replayed against the app on every run.

    PYTHONPATH=. python tools/parity_check.py            # offline replay of the saved Power BI answers (no VM needed)
    PYTHONPATH=. python tools/parity_check.py --tests    # ... plus the pytest suite and the real-app run (tools/app_smoke.py)
    PYTHONPATH=. python tools/parity_check.py --accept   # lock every item that matches now (do this after a verified slice)
    PYTHONPATH=. python tools/parity_check.py --freeze   # re-ask Power BI (VM + Power BI Desktop open) for the DAX batteries
    PYTHONPATH=. python tools/parity_check.py --sample 20 [--seed 1]   # quick task gate: 20 answers per battery file, read-only
    PYTHONPATH=. python tools/parity_check.py --only NAME [--sample N] # full replay of the named battery files, others sampled, read-only
    PYTHONPATH=. python tools/parity_check.py --only exit_model        # the exit-test model's saved answers only (no DAX batteries), read-only

A sampled or --only run is read-only: it writes neither PARITY_LEDGER.md nor baseline.json.gz, and it cannot be combined with
--accept or --freeze.  Its last line is PARITY GATE (SAMPLE) PASSED or FAILED.

Exit code 1 when a locked item stopped matching, any item differs from Power BI, the app crashed on an expression or the
imported VAT table changed.  Items Power BI answers but the app still refuses are listed as pending work (gap-reject),
they do not fail the gate.  Items where Power BI gives an error and the app refuses are counted on their own as
error-vs-refusal: they do not fail the gate either, and --accept locks them with the matches.  A DIFF listed in
tools/parity/known_diffs.json (made by tools/make_known_diffs.py) whose app answer is still the recorded one is a known-diff:
counted on its own, not failing, never locked; any other DIFF, or a listed row whose answer changed, fails.  Hunt batteries
(dax_battery_hunt_*.json) carry a Facts table per item.  The result is written to PARITY_LEDGER.md.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from analytics_studio.controller import _model_candidate_with_format_errors_as_blank  # noqa: E402
from analytics_studio.file_import import parse_file  # noqa: E402
from analytics_studio.transformations import infer_column_types  # noqa: E402
from tools import dax_oracle_diff as dax  # noqa: E402
from tools.table_oracle_diff import local_value  # noqa: E402

PARITY = ROOT / "tools" / "parity"
BASELINE = PARITY / "baseline.json"
BASELINE_GZ = PARITY / "baseline.json.gz"
LEDGER = ROOT / "PARITY_LEDGER.md"
DAX_BATTERIES = ["dax_battery", "dax_battery_review", "dax_battery_blank_logic", "dax_battery_filter_tables", "dax_battery_typed", "dax_battery_math", "dax_battery_tables", "dax_battery_tables2", "dax_battery_stats",
                "dax_battery_misc", "dax_battery_adversarial", "dax_battery_finance", "dax_battery_bonds", "dax_battery_filter_shapes", "dax_battery_filter_shapes2",
                "dax_battery_filter_shapes3", "dax_battery_filter_shapes4", "dax_battery_allselected", "dax_battery_var_tables", "dax_battery_earlier_arith",
    "dax_battery_boolean_scalar_rhs", "dax_battery_filter_transition", "dax_battery_boolean_filter_functions",
    "dax_battery_sdet_filters", "dax_battery_comments_booleans",
    "dax_battery_round2_scope", "dax_battery_round2", "dax_battery_critic_shapes",
    "dax_battery_round3", "dax_battery_round4", "dax_battery_round5", "dax_battery_diff_groups", "dax_battery_iferror_hard_errors", "dax_battery_concatenatex_order", "dax_battery_not_operator", "dax_battery_promoted_pending", "dax_battery_utf16_text", "dax_battery_evaluation_order", "dax_battery_allselected_shadow", "dax_battery_allselected_critic2",
    "dax_battery_xnpv", "dax_battery_scalar_misc2", "dax_battery_type_tests", "dax_battery_tocsv_tojson", "dax_battery_tocsv_tojson_extra", "dax_battery_tocsv_tojson_extra2", "dax_battery_linest", "dax_battery_linest_extra", "dax_battery_linest_extra2", "dax_battery_linest_extra3", "dax_battery_swi_extra", "dax_battery_swi_extra2", "dax_battery_swi_extra3", "dax_battery_ami_extra", "dax_battery_ami_extra2", "dax_battery_rollup_extra", "dax_battery_rollup_extra2", "dax_battery_rollup_extra3", "dax_battery_table_fns2", "dax_battery_var_scoping", "dax_battery_pending_extra", "dax_battery_pending_extra2", "dax_battery_misc3_extra", "dax_battery_misc3_extra2", "dax_battery_xnpv2", "dax_battery_gaps2", "dax_battery_gaps2_extra", "dax_battery_gaps2_extra2", "dax_battery_variant2_extra", "dax_battery_typed3_extra", "dax_battery_logic4_extra", "dax_battery_typed5_extra", "dax_battery_strict6_extra", "dax_battery_blank8_extra", "dax_battery_convert9_extra", "dax_battery_never10_extra", "dax_battery_currency11_extra", "dax_battery_double12_extra", "dax_battery_big13_extra", "dax_battery_topn14_extra", "dax_battery_trig15_extra", "dax_battery_logical17_extra", "dax_battery_collation18_extra", "dax_battery_textnum19_extra", "dax_battery_types20_extra", "dax_battery_linest21_extra", "dax_battery_swi22_extra", "dax_battery_xirr23_extra", "dax_battery_colstats24_extra", "dax_battery_info25_extra", "dax_battery_info26_extra", "dax_battery_blanktext27_extra", "dax_battery_bigorder28_extra", "dax_battery_naninf29_extra", "dax_battery_datestats30_extra", "dax_battery_typeerr31_extra", "dax_battery_roworder32_extra", "dax_battery_mixed33_extra", "dax_battery_counttext34_extra", "dax_battery_xnpvblank35_extra", "dax_battery_biground36_extra", "dax_battery_datevar37_extra", "dax_battery_oldtimes38_extra", "dax_battery_swiorder39_extra", "dax_battery_typeerr40_extra", "dax_battery_roworder41_extra", "dax_battery_mainfix43_extra", "dax_battery_xirr44_extra", "dax_battery_biground45_extra", "dax_battery_productx46_extra", "dax_battery_failtype47_extra", "dax_battery_missingfns48_extra", "dax_battery_swities49_extra", "dax_battery_typecols50_extra", "dax_battery_varxdates51_extra", "dax_battery_varxtopn52_extra", "dax_battery_maxxnan53_extra", "dax_battery_typeerr54_extra", "dax_battery_orderfree55_extra", "dax_battery_orderaudit56_extra", "dax_battery_orderaudit57_extra", "dax_battery_orderaudit58_extra", "dax_battery_orderaudit59_extra", "dax_battery_rankx60_extra", "dax_battery_rank61_extra", "dax_battery_stats62_extra", "dax_battery_text63_extra", "dax_battery_convert64_extra", "dax_battery_filter65_extra", "dax_battery_clean66_extra", "dax_battery_topndata67_extra",
    "dax_battery_scalar_misc2_extra", "dax_battery_scalar_misc2_extra2",
    "dax_battery_type_tests_extra", "dax_battery_type_tests_extra2"]
# Measured rows of the hunt, frozen once from the saved probe folders; each item may name its own Facts table ("facts").
HUNT_BATTERIES = sorted(path.stem for path in PARITY.glob("dax_battery_hunt_*.json"))
DAX_BATTERIES += HUNT_BATTERIES
# Exit-test model (XT_ tables, tools/exit_model.py): its saved Power BI answers are replayed locally, no VM or network.
EXIT_GROUP = "exit_model"
EXIT_ANSWER_FILES = [PARITY / "exit_pbi_answers.json", PARITY / "exit_pbi_answers_rounding.json", PARITY / "exit_pbi_answers_heldout.json"]
EXIT_CHUNK = 60  # items per pool task; XT-AB-008 alone takes about 60 s
# Known open differences in the exit model, kept here because tools/parity/known_diffs.json is not edited for this group.
EXIT_KNOWN_DIFFS = [
    # HP-061 is not listed: the app refuses it, so it is a gap-reject (pending work, not failing, not locked) on its own.
    {"id": f"{EXIT_GROUP}:HP-043", "powerbi": "0.150602", "app": "0.150603",
     "cause_group": "exit model: FORMAT(AVERAGE(Discount), \"0.000000\") differs in the sixth decimal (cause not yet analysed)"},
]
# Real workbooks: the Power BI answers saved by tools/table_oracle_diff.py are replayed against the app's own import.
TABLES = {
    "VAT": {"path": ROOT / "tests/Data/Vat File -Aug 2026.xlsx", "header_row": 12, "sheet_name": "VAT 5%",
            "report": ROOT / "tools/table_oracle_report_VAT.json"},
    "DSI": {"path": Path.home() / "Downloads/DSI.xlsx", "header_row": 6, "sheet_name": None,
            "report": ROOT / "tools/table_oracle_report.json"},
}


def load_baseline() -> dict:
    """The lock list: the gzip when it exists, the plain json as a fallback, an empty lock list when neither does.

    Both module names are read here, so tests can point them at a tmp folder."""
    if BASELINE_GZ.exists():
        with gzip.open(BASELINE_GZ, "rt", encoding="utf-8") as handle:
            return json.load(handle)
    if BASELINE.exists():
        print(f"note: {BASELINE_GZ} is missing, falling back to {BASELINE}", file=sys.stderr)
        return json.loads(BASELINE.read_text())
    return {"locked": [], "import_digests": {}}


def save_baseline(baseline: dict) -> None:
    """Write BASELINE_GZ atomically and byte-stable: fixed mtime, sorted keys, sorted locked ids.

    The bytes never depend on the clock or on the temporary file's random name, so saving the same lock list twice
    produces the same file.  BASELINE itself is never written any more."""
    payload = {**baseline, "locked": sorted(baseline.get("locked", []))}
    blob = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    folder = BASELINE_GZ.parent
    folder.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(dir=folder, prefix=".baseline.json.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as zipped:
            zipped.write(blob)
        os.replace(temp_name, BASELINE_GZ)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def freeze() -> None:
    """Ask the live Power BI Desktop once per DAX battery and save its answers next to the repo."""
    PARITY.mkdir(exist_ok=True)
    port = dax.port()
    version = dax.guest("(Get-Item (Get-Process PBIDesktop | Select-Object -First 1).Path).VersionInfo.ProductVersion").strip().splitlines()[-1]
    dax.ensure_facts(port)
    try:
        for name in DAX_BATTERIES:
            if name in HUNT_BATTERIES:  # frozen once; its rows need their own Facts tables, so they are not re-asked here
                continue
            expressions = json.loads((ROOT / "tools" / f"{name}.json").read_text())
            answers = dax.power_bi(expressions, port)
            assert len(answers) == len(expressions), (name, len(answers), len(expressions))
            (PARITY / f"{name}.json").write_text(json.dumps({
                "powerbi_version": version, "frozen": date.today().isoformat(),
                "items": [{"expr": e, "powerbi": a} for e, a in zip(expressions, answers)]}, indent=1))
            print(f"froze {name}: {len(answers)} answers from Power BI {version}")
    finally:
        dax.drop_facts(port)


def status(powerbi: str, ours: str) -> str:
    """match, gap-reject (Power BI answers, the app refuses), DIFF, or CRASH.

    A Power BI error answered by an app refusal compares equal here; classify() counts that case on its own as
    error-vs-refusal, so callers of status() see exactly what they always saw."""
    if ours.startswith("LOCAL-CRASH"):
        return "CRASH"
    if dax.same(powerbi, ours) or (powerbi.startswith("ERR") and ours.startswith("LOCAL-REJECT")):
        return "match"
    return "gap-reject" if ours.startswith("LOCAL-REJECT") and not powerbi.startswith("ERR") else "DIFF"


def load_known_diffs() -> dict[str, dict]:
    """Rows measured wrong on purpose and listed with the app's current wrong answer (tools/parity/known_diffs.json), by lock id."""
    file = PARITY / "known_diffs.json"
    known = {entry["id"]: entry for entry in json.loads(file.read_text())} if file.exists() else {}
    known.update({entry["id"]: entry for entry in EXIT_KNOWN_DIFFS})
    return known


def classify(row_id: str, powerbi: str, ours: str, known: dict[str, dict]) -> str:
    """status(), except that a Power BI error answered by an app refusal is counted on its own as error-vs-refusal, and a DIFF listed in
    known_diffs whose app answer is still the recorded one is known-diff (it does not fail the
    gate); a listed row whose answer moved to another wrong value stays DIFF, and one that now matches is reported by the caller."""
    result = status(powerbi, ours)
    if result == "match" and powerbi.startswith("ERR") and ours.startswith("LOCAL-REJECT"):
        return "error-vs-refusal"
    if result == "DIFF" and row_id in known and known[row_id]["app"] == ours:
        return "known-diff"
    return result


def _pick(name: str, items: list[dict], sample: int | None, seed: int) -> list[dict]:
    """A seeded sample of `sample` items, in file order; the whole list when it is None or not larger than the sample."""
    if sample is None or len(items) <= sample:
        return items
    chosen = sorted(random.Random(f"{name}:{seed}").sample(range(len(items)), sample))
    return [items[i] for i in chosen]


def saved_total() -> int:
    """How many saved Power BI answers exist (DAX batteries plus table reports), sampled or not."""
    total = 0
    for name in DAX_BATTERIES:
        file = PARITY / f"{name}.json"
        if file.exists():
            total += len(json.loads(file.read_text())["items"])
    for spec in TABLES.values():
        if spec["report"].exists():
            total += len(json.loads(spec["report"].read_text())["measures"])
    total += len(exit_answers() or [])
    return total


_EXIT_CONTEXT: tuple | None = None


def exit_answers() -> list[dict] | None:
    """The saved exit-model answers (three files, 663 items), or None when any file is missing."""
    if not all(file.exists() for file in EXIT_ANSWER_FILES):
        return None
    items: list[dict] = []
    for file in EXIT_ANSWER_FILES:
        items += json.loads(file.read_text())
    return items


def _exit_items(sample: int | None, seed: int, full: set[str]) -> list[dict] | None:
    """Exit items to replay (sampled like the other groups unless named in --only), or None when the answer files are missing."""
    items = exit_answers()
    if items is None:
        return None
    return _pick(EXIT_GROUP, items, None if EXIT_GROUP in full else sample, seed)


def _replay_exit(items: list[dict], known: dict[str, dict]) -> list[dict]:
    """Evaluate exit items with the XT_ local context, built once per process (generate_data and local_context are deterministic)."""
    global _EXIT_CONTEXT
    from tools import exit_check
    if _EXIT_CONTEXT is None:
        from tools import exit_model
        _EXIT_CONTEXT = exit_model.local_context(exit_model.generate_data())
    results = exit_check.run_local(items, context=_EXIT_CONTEXT)
    rows = []
    for item, result in zip(items, results):
        ours = result["local"]
        row_id = f"{EXIT_GROUP}:{item['id']}"
        rows.append({"group": EXIT_GROUP, "expr": item["expr"], "powerbi": item["powerbi"], "ours": ours,
                     "status": classify(row_id, item["powerbi"], ours, known), "id": row_id})
    return rows


def _replay_chunk(task: tuple) -> list[dict]:
    name, items, tables, exists, known = task
    if name == EXIT_GROUP:
        return _replay_exit(items, known)
    if not exists:
        return [{"group": name, "expr": "", "powerbi": "", "ours": "", "status": "NOT-FROZEN", "id": name}]
    rows = []
    for item in items:
        table = item.get("facts")
        ours = dax.local(item["expr"]) if table is None else dax.local(item["expr"], tables[table])
        row_id = f"{name}:{table}|{item['expr']}" if table is not None else f"{name}:{item['expr']}"
        rows.append({"group": name, "expr": item["expr"], "powerbi": item["powerbi"], "ours": ours,
                     "status": classify(row_id, item["powerbi"], ours, known), "id": row_id})
    return rows


def replay_dax(sample: int | None = None, seed: int = 0, only: list[str] | None = None) -> list[dict]:
    full = set(only or [])
    known = load_known_diffs()
    # --only exit_model alone replays the exit group and no DAX battery.
    dax_names = [] if full and full <= {EXIT_GROUP} else DAX_BATTERIES
    narrow = bool(only) and len(only) <= 3 and not full <= {EXIT_GROUP}

    # When running a sampled or narrow filter, sequential execution is instantaneous.
    if sample is not None or narrow:
        rows = []
        for name in dax_names:
            file = PARITY / f"{name}.json"
            if not file.exists():
                rows.append({"group": name, "expr": "", "powerbi": "", "ours": "", "status": "NOT-FROZEN", "id": name})
                continue
            battery = json.loads(file.read_text())
            tables = battery.get("facts_tables", {})
            for item in _pick(name, battery["items"], None if name in full else sample, seed):
                table = item.get("facts")
                ours = dax.local(item["expr"]) if table is None else dax.local(item["expr"], tables[table])
                row_id = f"{name}:{table}|{item['expr']}" if table is not None else f"{name}:{item['expr']}"
                rows.append({"group": name, "expr": item["expr"], "powerbi": item["powerbi"], "ours": ours,
                             "status": classify(row_id, item["powerbi"], ours, known), "id": row_id})
        exit_items = _exit_items(sample, seed, full)
        if exit_items:
            rows += _replay_exit(exit_items, known)
        return rows

    # Full replay: distribute chunks across a process pool
    from concurrent.futures import ProcessPoolExecutor
    from multiprocessing import get_context
    tasks = []
    CHUNK_SIZE = 2500
    for name in dax_names:
        file = PARITY / f"{name}.json"
        if not file.exists():
            tasks.append((name, None, None, False, known))
            continue
        battery = json.loads(file.read_text())
        items = _pick(name, battery["items"], None if name in full else sample, seed)
        tables = battery.get("facts_tables", {})
        if len(items) <= CHUNK_SIZE:
            tasks.append((name, items, tables, True, known))
        else:
            for i in range(0, len(items), CHUNK_SIZE):
                chunk = items[i:i + CHUNK_SIZE]
                tasks.append((name, chunk, tables, True, known))
    exit_items = _exit_items(sample, seed, full)
    if exit_items:
        for i in range(0, len(exit_items), EXIT_CHUNK):
            tasks.append((EXIT_GROUP, exit_items[i:i + EXIT_CHUNK], None, True, known))

    if os.environ.get("PYTEST_XDIST_WORKER"):
        workers = int(os.environ.get("PARITY_REPLAY_WORKERS", 8))
    else:
        workers = int(os.environ.get("PARITY_REPLAY_WORKERS", max(1, min(16, (os.cpu_count() or 2) - 2))))
    try:
        ctx = get_context("spawn")
        with ProcessPoolExecutor(max_workers=workers, mp_context=ctx) as executor:
            results = list(executor.map(_replay_chunk, tasks))
    except Exception as err:
        sys.stderr.write(f"tools/parity_check.py: replay_dax process pool failed ({err}); falling back to serial execution\n")
        sys.stderr.flush()
        results = [_replay_chunk(t) for t in tasks]

    return [r for sub in results for r in sub]


def import_digest(rows: list[dict], headers: list[str]) -> str:
    text = json.dumps([[repr(row[h]) for h in headers] for row in rows], ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def replay_tables() -> tuple[list[dict], dict[str, str], list[str]]:
    rows, digests, notes = [], {}, []
    for name, spec in TABLES.items():
        if not spec["path"].exists():
            notes.append(f"{name}: workbook {spec['path']} is missing, its saved Power BI answers were not replayed")
            continue
        options = {"header_row": spec["header_row"], **({"sheet_name": spec["sheet_name"]} if spec["sheet_name"] else {})}
        candidate = parse_file(spec["path"], options)
        types = infer_column_types(candidate.headers, candidate.rows)
        table = [dict(r) for r in _model_candidate_with_format_errors_as_blank(candidate).rows]
        digests[name] = import_digest(table, candidate.headers)
        for item in json.loads(spec["report"].read_text())["measures"]:
            ours = local_value(item["expr"], name, candidate.headers, types, table)
            rows.append({"group": f"table {name}", "expr": item["expr"], "powerbi": item["powerbi"], "ours": ours,
                         "status": status(item["powerbi"], ours), "id": f"table {name}:{item['expr']}"})
    return rows, digests, notes


def write_ledger(results: list[dict], baseline: dict, failures: list[str], notes: list[str]) -> None:
    groups: dict[str, dict[str, int]] = {}
    for r in results:
        groups.setdefault(r["group"], {}).setdefault(r["status"], 0)
        groups[r["group"]][r["status"]] += 1
    lines = [
        "# Parity ledger: Analytics Studio vs Power BI Desktop", "",
        f"Generated {date.today().isoformat()} by `tools/parity_check.py`. Power BI answers were saved from "
        f"Power BI Desktop {baseline.get('powerbi_version', '?')}; the gate replays them against the app on every run.", "",
        "Rule: a slice is finished only when it is compared with Power BI, its items are locked here "
        "(`--accept`) and the gate passes.  Locked items are never re-investigated, only guarded.", "",
        "| Group | Locked and matching | Match (not yet locked) | Error vs refusal | Pending (app refuses) | Known diff | Differs | Crash |",
        "|---|---|---|---|---|---|---|---|",
    ]
    locked = set(baseline.get("locked", []))
    for group, counts in groups.items():
        match_locked = sum(1 for r in results if r["group"] == group and r["status"] == "match" and r["id"] in locked)
        match_all = counts.get("match", 0)
        lines.append(f"| {group} | {match_locked} | {match_all - match_locked} | {counts.get('error-vs-refusal', 0)} | {counts.get('gap-reject', 0)} | "
                     f"{counts.get('known-diff', 0)} | {counts.get('DIFF', 0)} | {counts.get('CRASH', 0)} |")
    pending = [r for r in results if r["status"] == "gap-reject"]
    lines += ["", f"## Pending work ({len(pending)}): Power BI answers, the app refuses", ""]
    lines += [f"- `{r['expr']}` (Power BI: `{r['powerbi'][:60]}`) [{r['group']}]" for r in pending] or ["- none"]
    known_rows = [r for r in results if r["status"] == "known-diff"]
    if known_rows:
        known = load_known_diffs()
        lines += ["", f"## Known wrong ({len(known_rows)}): Power BI answers, the app answers differently, listed in tools/parity/known_diffs.json", ""]
        lines += [f"- `{r['expr'][:150]}` (Power BI: `{r['powerbi'][:40]}`, app: `{r['ours'][:40]}`) [{r['group']}; {known[r['id']]['cause_group']}]"
                  for r in known_rows]
    if failures:
        lines += ["", "## Failing", ""] + [f"- {f}" for f in failures]
    deviations = PARITY / "known_deviations.json"
    if deviations.exists():
        known = json.loads(deviations.read_text())
        lines += ["", f"## Known deviations from Power BI ({len(known)}): imprecise or unspecified in Power BI, each explained", ""]
        lines += [f"- `{k['expr']}`: Power BI {k['powerbi']}, app {k['app']} ({k['why']})" for k in known]
    if notes:
        lines += ["", "## Notes", ""] + [f"- {n}" for n in notes]
    lines += ["", "## Not yet compared with Power BI (no saved answers)", "",
              "UI screens side by side, text/Boolean results, VAR/RETURN, VALUES/SELECTEDVALUE, Infinity/NaN, "
              "other visuals, Power Query live sources, service features."]
    LEDGER.write_text("\n".join(lines) + "\n")


def _new_run_folder() -> Path:
    """One folder per gate run for every child's TMPDIR (short name, system temp folder); removed by _remove_run_folder."""
    return Path(tempfile.mkdtemp(prefix="pbi_gate_"))


def _remove_run_folder(folder: Path, children: list) -> None:
    """Stop the children this run started (if still running), then remove the run folder. Only this run's own folder."""
    for child in children:
        if child is not None and child.poll() is None:
            child.kill()
            child.wait()
    shutil.rmtree(folder, ignore_errors=True)


def _basetemp_arg(env: dict, name: str) -> list[str]:
    """--basetemp inside the run folder when the gate gave one (TMPDIR in env); nothing otherwise."""
    return [f"--basetemp={Path(env['TMPDIR']) / name}"] if env.get("TMPDIR") else []


def _start_pytest(env: dict) -> subprocess.Popen:
    """Run the whole suite without stopping at the first failure, spread over CPU cores when pytest-xdist is installed."""
    import importlib.util
    command = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rfE", *_basetemp_arg(env, "pytest")]
    if importlib.util.find_spec("xdist"):
        workers = int(os.environ.get("PARITY_WORKERS", max(1, min(16, (os.cpu_count() or 2) - 2))))
        command += ["-n", str(workers), "--dist", "worksteal"]
    log = tempfile.TemporaryFile(mode="w+")  # a file, not a pipe: a full pipe would stall the suite while the answers replay
    stats = Path(env.get("TMPDIR") or tempfile.mkdtemp(prefix="pytest-stats-")) / "pytest_stats.jsonl"
    # the hang reports go outside the run folder: it is removed when the gate ends
    hang_dir = os.environ.get("PARITY_LOG_DIR") or os.path.join(tempfile.gettempdir(), "as-test-hangs")
    process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, text=True,
                               env={**env, "ANALYTICS_STUDIO_STATS": str(stats), "ANALYTICS_STUDIO_HANG_DIR": hang_dir})
    process.log, process.stats = log, stats
    return process


def _start_journeys(env: dict, run_folder: Path) -> subprocess.Popen | None:
    """The user journeys (dark for all, light for j01, j02, j04, j05, j06, j07) in the background, beside the suite and the smoke."""
    runner = ROOT / "tools" / "studio_journeys.py"
    if not runner.exists():
        return None
    command = [sys.executable, str(runner), "--gate", "--out", str(run_folder / "journeys")]
    log = tempfile.TemporaryFile(mode="w+")
    process = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, text=True)
    process.log = log
    process.summary_path = run_folder / "journeys" / "summary.json"
    return process


def journey_fail_lines(summary_path: Path, output: str = "") -> list[str]:
    """`JOURNEY FAIL <jNN> <palette> <step>: <reason>` for every FAIL or XPASS step of a journeys run (UX3.7).

    Read from the run's summary.json; when it is missing or unreadable (the runner crashed), the FAIL/XPASS lines of
    the runner's own output are used, so the gate log always names the step and the reason.
    """
    try:
        rows = json.loads(Path(summary_path).read_text(encoding="utf-8"))["steps"]
    except (OSError, ValueError, KeyError, TypeError):
        rows = []
        for line in output.splitlines():
            found = re.match(r"(FAIL|XPASS) (\S+) (\S+) (\S+): (.*)", line)
            if found:
                rows.append({"status": found.group(1), "journey": found.group(2), "palette": found.group(3),
                             "step": found.group(4), "detail": found.group(5)})
    lines = []
    for row in rows:
        if row.get("status") in ("FAIL", "XPASS"):
            short = str(row.get("journey", "?")).split("_")[0]
            detail = " ".join(str(row.get("detail", "")).split())
            lines.append(f"JOURNEY FAIL {short} {row.get('palette', '?')} {row.get('step', '?')}: {detail[:300]}")
    return lines


def _output(process: subprocess.Popen) -> str:
    process.wait()
    process.log.seek(0)
    return process.log.read()


# a whole node id: a parameter part may hold spaces and dashes, so it ends at "]" before " - " or the end of the line
_TEST_ID = r"(tests/[^\s:]+\.py::[^\s\[]+(?:\[.*?\](?=\s+-\s|\s*$)|\[[^\s]*)?)"


def _passed_test_ids(output: str) -> set[str]:
    """Test node ids from the PASSED summary lines (`-rp`): the proof that a test really ran and passed."""
    found = (re.match(r"PASSED " + _TEST_ID, line) for line in output.splitlines())
    return {match.group(1) for match in found if match}


def _failed_test_ids(output: str) -> list[str]:
    """Test node ids from FAILED / ERROR / SUBFAILED summary lines (a subtest's parameters may hold spaces)."""
    ids = []
    for line in output.splitlines():
        if not line.startswith(("FAILED ", "ERROR ", "SUBFAILED")):
            continue
        found = re.search(_TEST_ID, line)
        if found and found.group(1) not in ids:
            ids.append(found.group(1))
    return ids


def _save_first_run_output(output: str) -> Path | None:
    """Write the whole first-run pytest output to a file, so the text of a failure that passes on re-run is not lost.

    The folder is the env var PARITY_LOG_DIR, or the system temp folder when it is not set.
    """
    name = None
    try:
        folder = Path(os.environ.get("PARITY_LOG_DIR") or tempfile.gettempdir())
        folder.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=folder, prefix=f"pytest_first_run_{datetime.now().strftime('%Y%m%d_%H%M%S')}_", suffix=".log")
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(output)
    except (OSError, ValueError):
        # ValueError covers UnicodeEncodeError (a lone surrogate in the output): no half-written file may stay behind
        if name is not None:
            try:
                os.unlink(name)
            except OSError:
                pass
        return None  # the gate result must not depend on whether the log could be written
    return Path(name)


def _finish_pytest(suite: subprocess.Popen, env: dict) -> list[str]:
    """Wait for the suite; a test that failed only in the parallel run is re-run alone before it counts as a failure."""
    output = _output(suite)
    print("pytest:", (output.strip().splitlines() or ["no output"])[-1])
    if getattr(suite, "stats", None) is not None:
        print("\n".join(pytest_stat_lines(suite.stats)))
    if suite.returncode == 0:
        return []
    saved = _save_first_run_output(output)
    print(f"pytest: first-run output saved to {saved}" if saved else "pytest: first-run output could not be saved")
    failed = _failed_test_ids(output)
    if not failed:
        return ["pytest suite failed (no test ids found in its output)"]
    still, flaky, hung, crashed, not_run, broken = [], [], [], [], [], []
    for number, test in enumerate(failed):  # one process per test: one that hangs cannot keep the others from running
        limit = _rerun_limit(test)
        hang_dir = Path(tempfile.mkdtemp(prefix="pytest-rerun-hang-", dir=env.get("TMPDIR")))
        try:
            rerun = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rfEp",
                                    *_basetemp_arg(env, f"pytest_rerun_{number}"), test], cwd=ROOT,
                                   env={**env, "ANALYTICS_STUDIO_HANG_DIR": str(hang_dir)},
                                   capture_output=True, text=True, timeout=limit)
            # a kept file = the process never came back from the test (tests/conftest.py); only faulthandler's time-out
            # stack in it says the test's own limit ended it
            kept = [path.read_text("utf-8", errors="replace") for path in hang_dir.glob("hang_*.txt")]
            died_hung = any(line.startswith("Timeout (") for text in kept for line in text.splitlines())
            died_crashed = bool(kept) and not died_hung
        except subprocess.TimeoutExpired:
            rerun, died_hung, died_crashed = None, True, False
        finally:
            shutil.rmtree(hang_dir, ignore_errors=True)
        if died_hung:
            hung.append(test)
            continue
        if died_crashed:
            crashed.append(test)
            continue
        named = _failed_test_ids(rerun.stdout) if rerun.returncode else []
        # a clean exit with nothing skipped ran the id; otherwise only a PASSED line says so
        passed = (rerun.returncode == 0 and " skipped" not in rerun.stdout) or test in _passed_test_ids(rerun.stdout)
        if test in named:
            still.append(test)
        elif rerun.returncode and not named:
            last = (rerun.stdout.strip().splitlines() or ["no output"])[-1]
            broken.append(f"pytest re-run failed: {test}: {last}")
        elif passed:
            flaky.append(test)
        else:
            not_run.append(test)
    if flaky:
        print(f"pytest: {len(flaky)} test(s) failed only beside other tests and passed when re-run alone:", ", ".join(flaky))
    return ([f"pytest failed: {t}" for t in still] + [f"pytest failed: {t} (hung: no end when re-run alone)" for t in hung]
            + [f"pytest failed: {t} (crashed: the process died when re-run alone)" for t in crashed]
            + broken + [f"pytest failed: {t} (the re-run did not run it)" for t in not_run])


def _rerun_limit(test: str) -> float:
    """Seconds one re-run may take: the test's own limit (tests/slow_tests.txt, else 120 s, tests/conftest.py) + 30 s."""
    limit = 120.0
    path = ROOT / "tests" / "slow_tests.txt"
    if path.exists():
        for line in path.read_text("utf-8").splitlines():
            parts = [part.strip() for part in line.rsplit("|", 2)]
            if len(parts) == 3 and not line.startswith("#") and parts[0] in (test, test.split("::")[0]):
                limit = float(parts[2])
    return limit + 30


def pytest_stat_lines(path: Path) -> list[str]:
    """The peak memory of each pytest worker and the ten slowest test files, from what tests/conftest.py wrote."""
    peaks, files = {}, {}
    try:
        for line in path.read_text("utf-8").splitlines():
            row = json.loads(line)
            if "files" in row:
                files.update(row["files"])
            else:
                peaks[row["worker"]] = max(row["peak_rss_mb"], peaks.get(row["worker"], 0))
    except (OSError, ValueError, KeyError):
        return ["pytest: no memory or time figures were written"]
    slow = sorted(files.items(), key=lambda item: -item[1])[:10]
    return ["pytest: peak RSS per worker (MB): " + (", ".join(f"{w} {m}" for w, m in sorted(peaks.items())) or "none"),
            "pytest: ten slowest test files (s): " + (", ".join(f"{f} {s:.0f}" for f, s in slow) or "none")]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--freeze", action="store_true", help="re-ask the live Power BI for the DAX batteries")
    parser.add_argument("--accept", action="store_true", help="lock every item that matches now")
    parser.add_argument("--tests", action="store_true", help="also run pytest and tools/app_smoke.py")
    parser.add_argument("--sample", type=int, default=None, metavar="N", help="replay only N seeded answers per battery file (read-only)")
    parser.add_argument("--seed", type=int, default=0, help="seed for --sample")
    parser.add_argument("--only", action="append", default=[], metavar="NAME", help="replay this battery file in full (repeatable; read-only)")
    args = parser.parse_args()
    partial = args.sample is not None or bool(args.only)
    if partial and (args.accept or args.freeze):
        print("error: --accept and --freeze need the full replay; they cannot be combined with --sample or --only", file=sys.stderr)
        return 2
    if args.sample is not None and args.sample < 1:
        print("error: --sample needs N >= 1", file=sys.stderr)
        return 2
    unknown = [n for n in args.only if n not in DAX_BATTERIES and n != EXIT_GROUP]
    if unknown:
        print("error: unknown battery name(s) for --only:", ", ".join(unknown), file=sys.stderr)
        return 2
    if args.freeze:
        freeze()
    baseline = load_baseline()
    try:
        first = next(PARITY.glob("dax_battery*.json"))
        baseline["powerbi_version"] = json.loads(first.read_text())["powerbi_version"]
    except StopIteration:
        pass

    # --tests: start the pytest suite and the real-app run in the background now, so they run while the answers replay
    env = {"QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": ".", **{k: v for k, v in __import__("os").environ.items()}}
    if not args.tests:
        return _gate(args, baseline, partial, env, None, None)
    run_folder = _new_run_folder()
    env["TMPDIR"] = str(run_folder)  # every child (pytest, app smoke) writes its temp files here, and only here
    suite = smoke = journeys = None
    try:
        suite = _start_pytest(env)
        journeys = _start_journeys(env, run_folder)
        if TABLES["VAT"]["path"].exists():
            log = tempfile.TemporaryFile(mode="w+")
            smoke = subprocess.Popen([sys.executable, "tools/app_smoke.py", str(ROOT / "tools/parity/_smoke")], cwd=ROOT, env=env,
                                     stdout=log, stderr=subprocess.DEVNULL, text=True)
            smoke.log = log
        return _gate(args, baseline, partial, env, suite, smoke, journeys)
    finally:
        _remove_run_folder(run_folder, [suite, smoke, journeys])


def _gate(args, baseline: dict, partial: bool, env: dict, suite, smoke, journeys=None) -> int:
    dax_rows = replay_dax(args.sample, args.seed, args.only)
    table_rows, digests, notes = replay_tables()
    if exit_answers() is None:
        notes.append(f"{EXIT_GROUP}: a saved answer file is missing ({', '.join(f.name for f in EXIT_ANSWER_FILES if not f.exists())}), the exit-test model was not replayed")
    results = dax_rows + table_rows

    failures = []
    locked = set(baseline.get("locked", []))
    for r in results:
        if r["status"] == "NOT-FROZEN":
            failures.append(f"{r['group']}: no saved Power BI answers (run --freeze)")
        elif r["status"] in ("DIFF", "CRASH"):
            failures.append(f"{r['status']} {r['id']}: Power BI {r['powerbi'][:50]} vs app {r['ours'][:80]}")
        elif r["id"] in locked and r["status"] not in ("match", "error-vs-refusal"):
            failures.append(f"REGRESSION (was locked) {r['id']}: Power BI {r['powerbi'][:50]} vs app {r['ours'][:80]}")
    known = load_known_diffs()
    seen_ids = {r["id"] for r in results}
    for r in results:
        if r["id"] in known and r["status"] not in ("known-diff", "DIFF", "CRASH"):
            notes.append(f"fixed, remove from known_diffs.json or EXIT_KNOWN_DIFFS: {r['id'][:160]} (now {r['status']})")
    if not partial:
        notes += [f"known_diffs.json or EXIT_KNOWN_DIFFS lists a row that no battery holds any more: {i[:160]}" for i in known if i not in seen_ids]
    for name, digest in digests.items():
        old = baseline.get("import_digests", {}).get(name)
        if old and old != digest:
            failures.append(f"table {name}: imported data changed since it was locked (digest {digest[:12]} vs {old[:12]})")

    if args.accept and not failures and not partial:
        baseline["locked"] = sorted(locked | {r["id"] for r in results if r["status"] in ("match", "error-vs-refusal")})
        baseline["import_digests"] = {**baseline.get("import_digests", {}), **digests}
        PARITY.mkdir(exist_ok=True)
        save_baseline(baseline)
        locked = set(baseline["locked"])
        print(f"locked {len(locked)} items")
    elif args.accept:
        print("not locking: the gate has failures")

    if suite is not None:
        failures += _finish_pytest(suite, env)
        if smoke is not None:
            out = _output(smoke)
            line = next((l for l in out.splitlines() if l.startswith("MEASURES THROUGH THE APP")), "no result line")
            print("real app:", line)
            if smoke.returncode or "0 different" not in line or "reopen: True" not in out:
                failures.append(f"real-app run failed: {line}")
        if journeys is not None:
            out = _output(journeys)
            line = next((l for l in out.splitlines() if l.startswith("journeys: ")), "no journeys result line")
            print(line)
            found = re.search(r"(\d+) FAIL, (\d+) XPASS", line)
            if journeys.returncode or found is None or int(found.group(1)) or int(found.group(2)):
                failures.append(f"user journeys failed: {line}")
                fail_lines = journey_fail_lines(journeys.summary_path, out)
                for fail_line in fail_lines:
                    print(fail_line)
                if not fail_lines:
                    print("JOURNEY FAIL ? ? ?: the runner gave no failing step; last output: " + " | ".join(out.strip().splitlines()[-3:])[:300])

    counts = {s: sum(1 for r in results if r["status"] == s) for s in ("match", "error-vs-refusal", "known-diff", "gap-reject", "DIFF", "CRASH")}
    if partial:
        # read-only: no PARITY_LEDGER.md, no baseline.json.gz
        print(f"replayed {len(results)} Power BI answers: {counts}; locked {len(locked)}")
        for n in notes:
            print("note:", n)
        for f in failures:
            print("FAIL:", f)
        print(f"sampled {len(results)} of {saved_total()} saved answers")
        print("PARITY GATE (SAMPLE)", "FAILED" if failures else "PASSED")
        return 1 if failures else 0

    write_ledger(results, baseline, failures, notes)
    print(f"replayed {len(results)} Power BI answers: {counts}; locked {len(locked)}")
    for n in notes:
        print("note:", n)
    for f in failures:
        print("FAIL:", f)
    print("PARITY GATE", "FAILED" if failures else "PASSED", "-> PARITY_LEDGER.md")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
