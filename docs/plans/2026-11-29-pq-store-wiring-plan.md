# Plan: run Power Query steps on the DuckDB store (Stage D2, wiring), version 3, 2026-11-29

Status: version 2 by Team-Planner after Team-Thinker TASK 26 (plan v1 judged not sound; findings 1 to 4 measured). To be attacked again (design only) before a coder starts. Parent plan: docs/plans/2026-11-21-scale-plan-v2.md (Stage D). User rules in force: no return to DAX functions; every update pushed to GitHub; each step ships alone and is useful alone; the engine's answer is the reference; a refusal by name is always allowed, a silent wrong value never.

## 1. Facts (measured by Team-Thinker, scratch probes in the d2_review folder, and by the Planner)

1. The proof tool (tools/pq_store_diff.py) compares SELECT output after some normalisation, not a stored table. Group sum, average and median come out as `103.305000000000000000`, `103.305.../3`; CTAS silently renames duplicate-looking headers (`['a','A']` becomes `['a','A_1']`) and the engine allows `__rn` as a header; the model-facing copy turns error cells into blanks, a store table would hold "Error: ..." text.
2. The tool's generators round-trip rows through Python (26 `store.execute` sites, at least 8 pull whole columns; `generate_sequence_sql` writes N-1 all-text tables and `str()`s every value; `inspect_store_columns` costs 1.2 s and 112 MB per 100k x 6). The tool is a proof harness, not something the app can import for preview or commit.
3. CSV store tables are all-text (csv_import.py creates `(h, "text")` for every header; model types are metadata). Parquet store tables are typed; on typed Parquet 62 probes gave 29 same, 10 refused (inspect_store_columns crash on ints), 13 loud SQL errors, 10 with different values. So typed Parquet is a large separate gap and affects Parquet only.
4. For a store source, project open builds the raw StoreCandidate and `continue`s before `transform_steps`: nothing is replayed. `drop_unreferenced(keep=...)` keeps only each source's `store.table`. There is no step undo in controller.py. 75 call sites of `_store_tables_loaded()`; 7 are Power Query refusals; 16 `apply_transformations` call sites (verified).
5. `job()` and `_exclusive()` raise StoreBusyError while any read lease is open (DAX background visuals hold leases); `request_cancel_readers` exists.
6. CTAS order: `row_number() OVER ()` over an ORDER BY subquery gave 0 order violations (threads 1 and 8, 200k and 3M rows); plain ORDER BY ties are not stable (735,411 tie pairs out of order at 3M rows), so every generated ORDER BY must break ties by `__rn`.

## 2. Goal

A user with a store-backed table can apply a growing list of Power Query steps; the work runs in DuckDB; the result is a persisted derived store table; every step not proven on the stored table is refused by name, per table, with the exact reason. In-memory tables keep the old engine unchanged.

## 3. Design decisions (to be attacked)

**A. Separate app module, not the tool.** A new small module `analytics_studio/store/pq_plan.py` produces SQL for a whitelist of ops with no Python row round trips and no facts query (facts from SQL, or none needed). The tool imports it and proves it against the engine on the MATERIALISED table (headers, order, every cell text form). The app never imports tools/.

**B. Derived table lifecycle.** Each store source keeps `store` (the table the model reads) and a new `raw_store` (the imported table). A commit materialises `store_derived` via CTAS from `raw_store` using the saved steps (a StoreJob with cancel); on success the source's `store` points at the derived table and the old derived table is dropped; `raw_store` and the derived table are both referenced so `drop_unreferenced` keeps both. Editing steps always re-runs from `raw_store` (new generation name). Project open validates both tables and does not replay. If the derived table is missing or stale, the source is shown as needing a refresh and Power Query is refused by name, never a silent fall back.

**C. Materialised-table verification.** For each whitelisted op the tool compares engine output with the stored derived table: header list exactly (CTAS rename check: refuse by name if the stored headers differ), row order by `__rn`, every cell text as the model would read it, column physical and model types, row count. New SQL carries a lint/test that every ORDER BY has the `__rn` tie-break.

**D. Model-facing semantics.** The derived table is read by the DAX route like an imported table: the plan names how error cells become blanks and how VertiPaq text rules apply (slice 1 ops create no error cells; later families must say).

**E. Locks.** The commit job requests reader cancellation first (`request_cancel_readers`), then takes the job lock; a preview that writes anything also takes it; the UI says "busy" by name if it cannot.

## 4. Stages

**E1 (slice, CSV only, no value-changing steps).** Whitelist: rename column, remove columns, keep columns, reorder columns, duplicate column, keep top rows, remove top rows, plus the project-state design B, per-table refusal replacing the project-wide one at the 7 sites (the other 68 `_store_tables_loaded()` sites reviewed one by one: allow, refuse by name, or unchanged, each listed), the commit job, preview (first N rows of the derived SQL, read-only), and tests on a real controller offscreen. Useful alone: a user can drop and rename columns of a 5-million-row CSV. Gate: tool comparison on the materialised table for every whitelisted op (headers, order, cells), sweeps, Team-Thinker PASS, full gate.

**E2 (value families, CSV, one family per sub-stage).** Order by risk: filter rows, sort (tie-break by `__rn`), trim/clean/case, replace, fill, split/merge, types, group (text forms of sum, average, median must equal the engine's after materialisation), pivot, unpivot, transpose, promote, error rows, append, merge queries. Each family is added only when the materialised-table comparison shows zero differs; everything else keeps a named refusal.

**E3 (Parquet).** Make `inspect_store_columns` and the SQL rules sound on typed columns (the 10 differing and 13 erroring probe families of TASK 26 are the starting list), then allow Parquet tables family by family.

**E4 (cleanup).** Remove the each-delimiter guard and old d0h test; keep the engine untouched.

## 5. Rules for every stage

- Planner writes the brief; coder (Antigravity, or the Sonnet fixer when its quota is out); Team-Thinker reviews from a copy; fix cycle until PASS; second failure on the same item goes to the Sonnet fixer; full gate; merge; push; HANDOFF, work log, progress page.
- analytics_studio/transformations.py stays read-only. Controller edits only at the named call sites.
- No wall-clock assertions; tests independent of order and xdist worker; every refusal has an end-to-end engine-versus-store test that fails by behaviour when the rule is removed.
- A case where the store would give a different value is a bug in the whitelist or module, never a documented difference.

## 6. Not in this plan

DAX functions, the Parquet DAX plan, iterators (SUMX and similar), any change to what the old engine returns, step undo (none exists).

## 7. Revision 3 after Team-Thinker TASK 27 (design B and the lock rules did not hold; design A and the E1 whitelist did, with four header pre-checks)

Measured findings that change the plan (probes in the d2_review scratch folder):
1. The project file cannot hold design B as written: `_validate_store_source` (project.py) rejects unknown keys in `store` (a `raw_store` key needs format v86), forbids `transform_steps` on a store source, and requires headers unique under ASCII case folding. `keep` lists exist at open (about line 8715) and save (about line 17093) and read only `store.table`. `drop_unreferenced` touches only tables named `src_...`; reload counts the highest `src_<id>_g<n>`, so derived-table names need their own scheme outside that counter.
2. "Drop the old derived table on commit" loses data: today the old table is dropped only AFTER the project saves. The same save-then-drop protocol is required.
3. Import-again/reload silently loses the steps (reload rebuilds the source record with `transform_steps: []`); reload and Save As copy both tables; table versions are in memory only, so a stale same-shaped derived table passes `validate_table`.
4. CTAS does not preserve the engine's headers. Four silent breaks: rename/duplicate to a case variant of another header (`A` becomes `A_1`), rename to an existing exact name (the engine raises, CTAS succeeds with `a_1`), rename/duplicate to `__rn` (the hidden order column is renamed), control characters in a name. `keep_columns ["c","a"]` returns source order (`['a','c']`), not the listed order. Row ops (keep/remove top rows, `__rn` dense 0..n-1 with `WHERE __rn >= k` and `__rn - k`) matched the engine with no facts query and no Python round trip.
5. The import limit is 1,000,000 rows (`run_large_import` default), so E1 serves tables of 100,000 to 1,000,000 rows, not 5,000,000.
6. Lock rules: `request_cancel_readers()` followed at once by `job()` raised StoreBusyError (the reader leaves its lease late); `StoreJob.cancel()` only sets an event and does not interrupt a running CTAS; `DuckStore.interrupt()` does (0.02 s, no partial table). `DuckStore.execute` is SELECT-only, so a writer method is needed.
7. The Transform dialog loops over all sources and reads `.rows`; 29 dialog references to `apply_transformations`; the commit path needs snapshot, grid replace, candidate maps, `model_types` and `compute_table_stats`; and `_commit_transform_steps` compares preview and confirm results.

**New first stage E0 (no controller change, ships alone, coder-ready):**
- `analytics_studio/store/pq_plan.py`: SQL for rename, remove, keep, reorder, duplicate column, keep top rows, remove top rows, from the engine's exact semantics (probe each op's engine behaviour first, including keep order and reorder inputs). No facts query, no Python row round trip. Name pre-checks before any SQL, copying the engine's texts: missing column; the engine's duplicate rule; ASCII-fold duplicates and the `__` prefix; control characters, empty or space-only names, more than 512 headers.
- `DuckStore` writer method for CTAS: sets the table version, checks the stored header list after creation, drops the half-built table on failure or cancel; plus a cancel hook calling `DuckStore.interrupt()` and a bounded wait for readers (no new reader lease while a commit is pending).
- The tool compares the MATERIALISED table (headers exactly, row order by `__rn`, every cell text, `__rn` density, row count) against the engine for every op on random tables (CSV all-text store tables) at 400, 2000 and 20000 rows, plus 513 columns and a chain of two derived tables; any stored-header difference is a named refusal.
- Tests: engine versus store for each op and each of the four header traps; cancel and failure leave no stray table; sweeps exit 0; the engine file and the controller are untouched.

**Then E1a** (after a Team-Thinker attack on a written project-state spec): one grid command (remove or rename columns of a large table) with the v86 fields for steps and the derived table, a derived-table name scheme outside `src_<id>_g<n>`, the save-then-drop order, `drop_unreferenced` keep lists at open and save, a reload that either re-applies the steps or says loudly that they were cleared, `model_types` and stats for the new table, size accounting for raw plus derived (Save As, reload disk check). **E1b:** the Transform dialog and row ops. E2 to E4 as in section 4.

## 8. Stage E1a project-state spec (draft by Team-Planner, 2026-11-29, to be attacked by Team-Thinker before any coder starts)

E0 is merged (main 09a19f5). E1a is the first stage that touches the project file and the controller: one grid command pair on a STORE-BACKED table, "Remove column" and "Rename column", built on pq_plan and `create_table_as_select`. The Transform dialog and the 7 refusal sites stay as they are (named refusal for store tables); E1a does not lift them.

**8.1 Project file (format v86).** A store source keeps its current `store` dict. A new optional key `store.derived` holds: `raw_table` (the imported table name), `raw_headers`, `raw_row_count`, `steps` (the list of E0-whitelisted step dicts applied in order). `store.table` is then the derived table the model reads; without `derived`, `store.table` is the imported table as today. `transform_steps` stays `[]` for store sources (validator rule unchanged). The validator accepts `derived` only with a store source, checks the step ops against the E0 whitelist, and keeps the headers-unique-under-ASCII-fold rule on the derived headers. Older builds refuse a v86 project that has `derived` (format bump).

**8.2 Table names.** Derived tables are named `src_<id>_g<n>_d<k>` (k = 1, 2, ...). The generation counter at reload counts only names matching `src_<id>_g<n>` exactly (anchored regex, no `_d` suffix) so derived names never move it. `drop_unreferenced` reclaims any `src_` table not in the keep list; the keep list (at open and at save, the two sites that build it today) becomes every source's `store.table` plus `store.derived.raw_table`.

**8.3 Commit protocol (one StoreJob).** (1) Check the removed or renamed columns are not used by measures, visuals, relationships, calculated columns or the key/date table (`_columns_used_in_project` style check); if used, refuse by name before anything runs. (2) `commit_pending()`; `request_cancel_readers()`; bounded `wait_for_readers`; `job()`. (3) steps = existing `derived.steps` + the new step, applied from `derived.raw_table` through `plan_step`; named refusal or engine-text refusal stops here with the exact reason. (4) `create_table_as_select` into `..._d<k+1>` (cancel-aware; failure or cancel leaves nothing). (5) `compute_table_stats` for the new table and `model_types` mapped by header from the previous table (E1a ops never change a column's type). (6) On the UI thread, in the finished handler: swap the StoreCandidate in `_loaded_candidates`, `_raw_candidates`, `_query_candidates`, `grid.replace_data`, update the `store` record (new table, headers, physical_types, row_count, `derived` with steps appended), `_dirty`, refresh model view and report. (7) The OLD derived table is NOT dropped here: it stays referenced by nothing but is reclaimed by `drop_unreferenced` only AFTER the next successful project save (today's order). Discard or crash before save: the saved project still names the old derived table, which still exists, so the project opens as saved.

**8.4 Open.** The loaded source is validated with `validate_table` for BOTH `store.table` and `derived.raw_table` (columns and row count). A missing or invalid table gives today's "Table missing" refusal for that source: no silent fallback, no replay. Rebuilding a derived table from the raw table and the steps is E1c, not E1a.

**8.5 Import again / reload.** The new source record has no `derived`; if the old record had `derived.steps`, reload first asks (named confirm text: "The saved Power Query steps for this table will be cleared") and then clears them loudly; there is no silent drop. The reload disk-space check and Save As count the raw table and every referenced derived table.

**8.6 Staleness.** The only way the raw table changes is reload (which clears `derived`), so no fingerprint is added; `validate_table` on both tables is the open-time check, and E1a's tests include a derived table with a wrong column list and a wrong row count.

**8.7 Locks.** The command refuses by name if the store is busy (another job, or readers that do not leave within the bounded wait); no new read lease is granted while `commit_pending()` is set; the flag is always cleared in `finally`.

**8.8 UI.** Grid header menu on a store-backed table: "Remove column", "Rename column" (hidden for in-memory tables, which keep the old path). Each shows a progress dialog with Cancel using the existing `ProgressDialogBinder`. Status text names the refusal reason exactly.

**8.9 Not in E1a.** The Transform dialog, the other 5 E0 ops in the UI (reorder, duplicate, keep columns, keep/remove top rows), value-changing steps, Parquet, undo, rebuild of a missing derived table.

**8.10 Tests.** Controller-level offscreen tests: apply remove then rename on a real store-backed project, save, close, reopen (derived table and steps survive, old derived table reclaimed after the save), crash-before-save simulation (project file unchanged, old derived table still exists), import-again with steps (confirm text, steps cleared), measure used column refusal, busy store refusal, cancel mid-CTAS (nothing changes, nothing left), v86 validator accept/reject cases, `drop_unreferenced` keep lists at open and at save, file size and Save As copy both tables.
