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

## 9. Revision after Team-Thinker TASK 30 (section 8 is superseded where this section differs)

False or loose points in section 8, corrected: the used-column check (8.3 step 1) in the controller (`_columns_used_in_project`) covers only relationships, calculated columns and measures; the project also names columns in visual `fields` and `field_aggregations`, report/page/visual filters (including the Top N `order_by.column`), the model table's `key_column`, `date_column`, `column_sort_by` (category and sort column), `group_by_columns`, `column_summarizations`, `column_types`, and the source record's `store.column_types`, and the project validator accepts dangling references to all of them (measured). `plan_step` plans ONE step on ONE named table, so E1a plans only the NEW step on the previous derived table; `derived.steps` is provenance and the raw table is kept for a later rebuild (E1c). `validate_table` needs physical types, so `derived` also holds `raw_physical_types`. A Parquet record needs `source_arrow_types` with one entry per header, so Parquet is refused by name in E1a. The format bump makes EVERY project saved by the new build v86 and unreadable by a v85 build, with or without `derived`; a v85 to v86 migration step is needed. Commit and reload already share a controller contract (`_cancel_store_requests_for_job`, `_refresh_store_after_job`, validate-before-swap with snapshot and restore, `_drop_orphan_table` on failure) that E1a must reuse together with the E0 lock pieces. A cancel or failure at any step after the CTAS (stats, validation, swap) must drop the new table. `k` in `_d<k>` is computed as 1 + the highest `_d<n>` among existing table names. Each commit before a save leaves one full-size copy until the next save, so the commit needs a free-space check like the reload's (1.1 x current data size). The reload confirm for cleared steps goes into `reloadLargeTable` BEFORE the job starts, and the "columns differ" diff compares against `derived.raw_headers`; every new field lives INSIDE `store` so `{**s, **source_record}` cannot keep stale data. `.bak` recovery of a project saved before the last save fails loudly (missing table): a known limit.

**Slices.**
- **E1a-0 (Qt-free kernel plus format, no controller change, coder-ready):** new module `analytics_studio/store/derived_state.py` with: `next_derived_table_name(source_id, existing_tables)`; `build_derived_record(...)`; `keep_tables(project)` (every store source's `store.table` plus `store.derived.raw_table`); `find_column_references(project, table_id, columns)` returning every reference with its location (all places listed above, case-insensitive like the existing walker, plus a DAX-expression scan at least as conservative as `_columns_used_in_project`); `remap_after_remove` and `remap_after_rename` for `column_types`, `store.column_types`, model table fields and the candidate's `model_types`. `project.py`: format v86, `_migrate_v85_to_v86`, validator for `store.derived` (CSV sources only: `raw_table`, `raw_headers`, `raw_physical_types`, `raw_row_count`, `steps` whitelisted to the E0 ops, `raw_table != table`, derived headers unique under ASCII fold, no Parquet). Tests against the real `validate_project` and the real `ProjectStore.drop_unreferenced`, one test per reference location and per validator rule, plus a scratch end-to-end of the kernel (build record, save, reopen, validate, reclaim, Save As).
- **E1a-1 (controller):** "Remove column" only, CSV only, from the grid header menu, with the commit protocol of 8.3 as corrected above; Parquet and in-memory tables unchanged; the keep lists at open (~8715) and save (~17093) call `keep_tables`.
- **E1a-2:** "Rename column", then the remaining E0 ops.

Test list additions (8.10): save, reopen, save again, Save As, open the copy; two commits then discard; two commits then save (middle table reclaimed, a third commit picks `d3` even if a stray `d2` exists); derived with missing raw table (refusal by name, no drops for any source); cancel and failure in stats and in validation leave no orphan; one used-column test per reference location; DAX measure over another column unchanged across a remove; Parquet refused; reload with steps (declined confirm leaves everything, accepted confirm clears and reclaims after the next save); v86 accept and reject cases, v85 build refusing a v86 file, migration from v85; busy-store refusal and `commit_pending` cleared after a failure.

## 10. Re-plan of E1b after mapping the Transform dialog (2026-11-29, for Team-Thinker attack before any coding)

Facts read in the code (file:line from the read-only map, controller.py and analytics_studio/local_table_dialogs.py at main cc0a8c6):
1. The Transform data dialog is a Qt Widgets QDialog, `TransformDataDialog` (local_table_dialogs.py:4369, file of 13,352 lines), not QML. QML has only the ribbon button (Main.qml, commandId "data.transform") which calls `transform_data_dialog` (controller.py ~11552).
2. Every edit in the dialog re-runs `apply_transformations` over the FULL in-memory rows (about 30 call sites), then shows the first rows; column profiles, type inference, reference/append/merge queries and the M script sync also read `candidate.rows`. Source refresh (`_raw_candidate_for_source`, ~14012) raises for store sources. OK (`_commit_transform_steps`, ~14762) replays the engine and compares snapshots, then persists `data_sources[i]["transform_steps"]`; project.py forbids `transform_steps` on store sources (project.py:403), whose steps live in `store.derived.steps` (cap 256).
3. The gate `_store_tables_loaded()` (controller.py:2213) blocks the dialog for every table of a project that has any store table.
4. `plan_step` supports 7 of the dialog's 55 ops: rename_column, remove_column, keep_columns, reorder_columns, duplicate_column, keep_top_rows, remove_top_rows. All seven already have grid-header commands (E1a-1 to E1a-4).
5. The store path can only append a step (no undo, no edit or delete of an earlier step; rebuild from the raw table is not built).

Options:
- A. Store mode inside the existing dialog, limited to the 7 ops. Cost: rewrite of the preview, profile, type, commit and refresh layers inside a 13k-line dialog; value: nothing the grid menu does not already do.
- B. No dialog work now. Next stage E2a extends `pq_plan.plan_step` and the proof tool to the most used value ops (filter rows, sort rows with `__rn` tie-break, remove duplicates, remove blank rows, trim and clean text, replace values, change type), each op proved against the engine by tools/pq_plan_diff.py on materialised tables before any UI, then exposed through grid commands on the same shared store-step path (header menu entries, small dialogs). A dialog for store tables comes after the ops exist.
- C. A new small QML "Applied steps" panel for store tables (list of `store.derived.steps` with the step texts, an "Add step" op chooser that opens the per-op small dialogs of B, Remove last step by rebuild from the raw table as slice E1c), leaving the 13k dialog untouched and refusing "Transform data" for store tables with a pointer to the panel.

Planner recommendation (guess, to be attacked): B now (ops with proof are the real work and they are needed by A and C), then C; A rejected.

Questions for the attack: is B's op order right for large CSV (all-text columns: filter, sort and change type on text columns must equal the engine on typed values, which the engine infers; where does the store's text-to-type conversion for filter/sort live: in the plan or in `column_types` bookkeeping)? Does any op in the proposed E2a set change the column set or order in a way that breaks `remap_after_*` and `find_column_references`? Is "Remove last step by rebuild from raw" (E1c) a prerequisite for B because users will mis-click filters and sorts on a million-row table with no undo? What is the smallest first E2a slice that is still useful to the user?

### 10.1 Outcome of the Team-Thinker attack (TASK 38: ACCEPT WITH CHANGES, 2026-11-29)
All five facts of section 10 were verified. Option A (store mode inside the 13k-line dialog) stays rejected. Changes to option B, now the plan of record:
1. **Split E2a.** Group 1 needs no column facts and is planned purely: filter_rows with text operators (equals, not_equals, contains, does_not_contain, begins/ends_with and negations, is_blank, is_not_blank, is_null, is_not_null), remove_duplicates, remove_blank_rows, trim_text, clean_text, replace_value (non-null replacement only; a null replacement is refused by name until NULL versus the empty string is checked on the DAX route). Group 2 needs facts about the whole column and is a later slice: sort_rows and numeric filters (the engine decides numeric versus text for the WHOLE column from its content, and its number grammar is Python `Decimal(text.strip())`), date filters, and convert_type (a blank cell in a numeric column becomes an error cell in the engine, later steps see error cells, and the engine re-runs the final conversion retroactively over later steps; convert_type is deferred until blank and error cells are defined). The grid's view filter and sort (table_model.py, model types plus TRY_CAST) are a different rule and must not be reused. `plan_step` stays pure; group 2 gets one scalar fact SQL run under the same lock in the commit job and passed in as `facts`.
2. **Format bump.** Every new op needs FORMAT_VERSION 88 (an empty `_migrate_v87_to_v88`), the ops added to the validator whitelist with per-op field validation (operator, value, replacement), and a test that an older build refuses the file by UnsupportedProjectVersion (the TASK 36 lesson).
3. **Undo first.** Row-dropping steps are the first with real regret risk and there is no undo. E1c-lite: an "Undo last step" in the same session, a pointer swap to the still-present previous derived table (record, steps[:-1], model_types, stats restored); refused by name after a save (the previous table is reclaimed then), and for column steps when the project outside the store record changed since the commit. Rebuild from the raw table after a save (full E1c) comes later, non-column steps first.
4. **Per-table gate.** `_store_tables_loaded()` blocks Transform data for every table of a project that has any store table (small lookup tables included); section 4 promised a per-table refusal that was never done. It is a separate slice after a read-only map of the dialog's source loop in a mixed project and of queries that reference, append or merge a store table.
5. **Measure.** One 1,000,000-row run per kernel (CTAS time and memory for remove_duplicates, which uses a window over all columns, and for filter), reported, never asserted by wall clock. The proof tool's tables stop at about 150,000 rows; the 1,000,000 claim rests on set-based SQL and the controller-level runs.

Order of the next slices: **E1c-lite** (undo last step this session), **E2a-1** (group 1: proof first in pq_plan and tools/pq_plan_diff.py, then format 88 and the UI: Filter rows, Remove duplicates, Trim and Clean from the header menu), **E2a-2** (facts group: numeric filters and sort), then the per-table gate, then convert_type and the rest of E2.

## 11. Slice E2a-2: sort and numeric filters on store tables (design by Team-Planner 2026-11-29, to be attacked by Team-Thinker before any coder starts)

Facts read in transformations.py (by name): `_sort_rows`, `_filter_rows`, `_filter_value_matches`, `_parse_number`, `_NUMERIC_FILTER_OPERATORS`.
1. **sort_rows** (step `{op, column, direction}`): empty cells (None or "") go LAST in both directions; the other cells sort NUMERICALLY when EVERY non-empty cell parses with `Decimal(text.strip())` and is finite, else as TEXT by `cell_to_text(...).casefold()` (single column, case_sensitive False). Python's sort is stable, `reverse=True` keeps the original order of equal keys. So the SQL order is: empty last, key (asc or desc), `__rn` ascending as the tie break; output `__rn` renumbered dense from 0 by `row_number() OVER (ORDER BY ...) - 1`.
2. **Numeric filters** (`greater_than`, `greater_than_or_equal`, `less_than`, `less_than_or_equal`, value parsed by `_parse_number`): empty cells are dropped; any non-empty cell that does not parse raises "Value 'x' in row N of column 'c' is not a valid number." with N the 1-based row position in the CURRENT row order at the first bad cell; so the store must also give that text.
3. **Why facts are needed.** Whether the column is numeric is a property of the WHOLE column, and the number grammar is Python's Decimal (exponent forms, signs, spaces, underscores are rejected, very long digit strings are exact). DuckDB DECIMAL is bounded (38 digits) and its text-to-number casts differ. Casefold differs from `lower()` outside ASCII, and DuckDB's default ordering is not code-point order.

Design (to be attacked): `plan_step` stays pure; a facts query is run in the commit job under the same lock and its result passed as `facts`.
- **Numeric fact (exact, no Python round trip of the column):** with a SAFE regex `^[ ]*[+-]?[0-9]{1,18}(\.[0-9]{1,18})?[ ]*$` (the whitespace set must be checked against `str.strip` in the engine: Python strip removes all Unicode whitespace, so the regex allows only plain spaces and every cell with other whitespace goes to the distinct-odd-cells check), count non-empty cells and cells matching the safe grammar. If all non-empty cells match: numeric path with `CAST(trim(...) AS DECIMAL(38,18))` (18 digits each side is exactly representable). Otherwise fetch the DISTINCT non-matching non-empty cells (cap, for example 10,000; more than the cap: refuse by name) and run the engine's own `_parse_number` on each in Python (only the distinct odd cells, never the column): if ANY parses, the engine sees an exotic number the SQL path cannot represent exactly: refuse by name ("the column holds numbers in a form the store cannot compare exactly yet"); if NONE parses, the column is definitely not numeric: text path (sort) or the engine's "not a valid number" error with the row position of the first bad cell (numeric filter; one more facts query: min `__rn` among bad cells, position = rank in the current order +1, which equals `__rn + 1` because `__rn` is dense).
- **Text sort:** only when every non-empty cell is ASCII (fact: count of non-ASCII cells = 0). Then `lower()` equals `casefold()` and ASCII binary order equals code-point order (the coder must find DuckDB's spelling for a binary, code-point ordering of `lower(col)` and prove it against the engine). Non-ASCII cell in a text sort: refuse by name until a casefold table is proven (candidate: register a Python UDF casefold for only those distinct values, then join: a later slice).
- **Facts must be read from the same table version the CTAS reads** (same lock, same job) and the plan must carry the facts it used so the proof tool and the tests can compare engine vs store on generated tables with all the cell kinds: signs, leading/trailing spaces, tabs, NBSP, "1e5", "0x10", "1_000", "١٢٣" (Arabic digits, Decimal accepts them), "٫", "Infinity", "NaN", "-0", "+.5", "5.", ".5", 40-digit numbers, empty and spaces-only cells, mixed numeric and text, duplicates for stable ties.
- **Proof first** in tools/pq_plan_diff.py like E2a-1 Part A (the tool must pass facts into plan_step exactly as the controller will), then controller commands, project format 89 (ops sort_rows and the four numeric operators in the validator whitelist; older builds refuse), then menu items ("Sort ascending/descending as a step" is NOT the grid's view sort: name it "Sort rows (permanent step)…" and keep the view sort untouched), then date filters and is_earliest/is_latest and convert_type later.
- **Model-type rule:** after a sort or numeric filter the model types stay; numeric filters on a text-typed column that the engine would treat as numeric are allowed (the engine decides from the content); on a date-typed column the numeric operators follow the same facts.
- **Measure (report only):** one 1,000,000-row run of the facts queries plus sort CTAS (time, peak memory) for a numeric and a text column.
- **Questions for the attack:** is the safe-regex-plus-distinct-odd-cells design exact (can a cell match the safe regex and still parse differently, or fail to parse in Python? whitespace set of `str.strip`; fullwidth and other Unicode digits that Decimal accepts); is DECIMAL(38,18) ordering exact for all safe cells; does the stable tie break by `__rn` equal Python's stability for descending; empty cells: is "   " (spaces only) empty for the sort (it is NOT: `row[column] == ""` only) and what does `_parse_number("   ")` do (error), so a spaces-only cell makes the column text; is the casefold refusal too restrictive for real files (names with accents are common): propose the UDF-on-distinct-values alternative and its cost at 1,000,000 rows with 500,000 distinct values; what is the smallest first slice (numeric filters alone, no sort?).

### 11.1 Outcome of the Team-Thinker attack (TASK 47: ACCEPT WITH CHANGES, 2026-11-29; where it differs from section 11, this section wins)
1. **Sort is not casefolded.** The step runs `_sort_rows(..., case_sensitive=True)` (transformations.py, the sort_rows branch), so the order is plain code-point order of the cell text. Section 11's "casefold" premise was wrong; `lower()` would be silently wrong ("Zebra" sorts before "apple" in the engine). DuckDB's default `ORDER BY "c"` equals code-point order (30,000 random strings, 0 mismatches; `default_collation` is empty and the proof tool asserts it). No ASCII-only refusal and no casefold UDF are needed. The engine's sort is not Power BI's culture sort: a question for the parity ledger, not for the store.
2. **Filter value grammar.** Casting the value to DECIMAL(38,18) rounds values with more than 18 fraction digits (measured wrong rows). Parse the value with the engine's `_parse_number`, normalise, allow only exponent at least -18 and adjusted() at most 19, emit a digits-only literal, otherwise refuse by name. The engine's value error comes first, even on an empty table.
3. **Order of rules for a numeric filter.** The engine stops at the first unparseable non-empty cell in row order, whatever exotic cells come earlier: (a) value error, (b) an unparseable cell exists: the engine's text with position `__rn` + 1 of the first one (Python `repr` of the cell as read from the store), (c) else an exotic parseable cell exists: refuse by name, (d) else SQL with CASE plus CAST (never TRY_CAST, never `AND`). For sort: any unparseable odd cell means the text path; refuse only when every odd cell parses.
4. **No 10,000 distinct-cell cap.** Stream the odd cells in `__rn` order, parse each with the engine's `_parse_number` (cache repeats), stop at the first unparseable one; cap only a run of consecutive parseable odd cells.
5. **Safe regex** widened to `^[ ]*[+-]?([0-9]{1,18}(\.[0-9]{0,18})?|\.[0-9]{1,18})[ ]*$`, used with `regexp_full_match` (`$` differs between Python and DuckDB on "5\n"). Python `Decimal("1_000")` parses (section 11 fact 3 was wrong about underscores).
6. **Controller path.** The pre-check needs a "facts pending" result so it does not refuse every numeric filter; facts-dependent refusals surface only in the job and reach the status line (a dialog that already closed cannot keep them: say so and test it); facts queries need the same interrupt watcher as the CTAS; both read the immutable previous table; steps never store facts; `_FILTER_PHRASES` and `_store_value_step_type_refusal` need the four numeric operators.
7. **Sort SQL needs its own template** (not `_row_select`, which renumbers by the source `__rn`): `row_number() OVER (ORDER BY (empty flag), key DIR, "__rn") - 1`, empties last in both directions in original order, `__rn` ascending as the tie break for both directions (equals Python's stable `reverse=True`); a spaces-only cell is not empty.
8. **Format 89** with an empty `_migrate_v88_to_v89`, `sort_rows {op, column, direction}` and the four numeric operators (value accepted by `_parse_number`) in the validator; the numeric operator set stays separate from the twelve text operators.
9. **Proof generator** must contain pairs differing only at digits 11 to 18 (a DECIMAL(38,10) mutant survived random cells), equal numbers in different forms, empties, spaces-only, the odd cells, exotic-only, unparseable-only and mixed columns, and descending.
Order of sub-slices: **S1** facts, value grammar and the four numeric filters in the plan and proof tool (brief E2a2S1.md); **S2** controller commands, format 89, labels, menu entries; **S3** sort proof (numeric and text, both directions); **S4** sort controller and menu "Sort rows (permanent step)…" (touches undo, remove top rows and grid paging); **S5** date filters. Also queued from Team-Thinker TASK 46 (not blocking): the grid's quick filter stays on after a store step (grid can show 0 rows while the status says N rows left; old behaviour, now easier to hit), status texts say "Trim Text" where the menu says "Trim text", one missing test (Enter in the Replace "Value to find" field).

### 11.2 Outcome of S3 and the Team-Thinker review (TASK 50: PASS, 2026-11-30; merged and gated)
1. **S3 is merged.** `plan_step` plans `sort_rows` (its own SQL template: empty flag ASC for both directions, key, source `__rn` ascending as the tie break, `row_number() - 1` as the new `__rn`); `sort_rows` sits in `_PLAN_ONLY_OPS` until S4 moves it into `_SUPPORTED_OPS` together with the project validator.
2. **Connection settings (required before S4 ships).** The text order and the empty and tie order depend on `default_collation` ('' = code-point order) and `default_order` ('asc'). Measured with DuckDB 1.5.5: `nocase` or `noaccent` and `default_order='desc'` silently change the order; equality-based facts also depend on the collation. S4 must (a) read both settings in the job on the same connection and refuse by name unless they are '' and 'asc', in one reusable function, and (b) harden `_sort_select` with explicit `ASC` on the flag, the tie break and the outer `ORDER BY`, and `COLLATE "BINARY"` on the text key. The text filters are not guarded in S4 (loud). A store-level check at connection open is better than a per-job check; later.
3. **Known loud limits:** unusual number forms with no word refuse the sort; more than 100,000 unusual numbers before the first word refuse a text column with the run-cap text (a cheap sufficient test for "text" would be an ASCII letter other than e or E; optional); the final `ORDER BY "__rn"` cannot be observed through any reader and stays as a structural test; text order is code-point order, not Power BI's culture order (parity-ledger question).
4. **Next:** S4 (brief E2a2S4.md): sort controller command, project format 90, "Sort rows (permanent step)…" dialog, undo and grid-paging interplay; then S5 date filters; then the per-table Transform gate; then convert_type.

## 12. Slice E2a-2 S5: date filters on store tables (design by Team-Planner 2026-11-30, to be attacked by Team-Thinker before any coder starts)

Engine facts read by NAME in transformations.py (`_filter_rows`, `_filter_value_matches`, `_parse_row_date_or_datetime`, `_to_comparable_datetime`, `_DATE_FILTER_OPERATORS`, `_DATE_VALUE_REQUIRED_MESSAGE`; Python 3.14.4 on this machine; the date grammar of `date.fromisoformat` and `datetime.fromisoformat` is Python-version dependent):
1. Operators: `date_before`, `date_after`, `date_on_or_after`, `date_on_or_before` (a value) and `is_earliest`, `is_latest` (no value). The step validator refuses a date operator whose value does not parse ("Transformation step N needs a valid date (yyyy-mm-dd) or datetime value.") or carries a `parameter`.
2. A cell is parsed by `_parse_row_date_or_datetime`: None or "" gives None; otherwise `str(v).strip()`, then `date.fromisoformat`, then `datetime.fromisoformat(s.replace("Z", "+00:00"))`, else None. A cell that does not parse NEVER raises and never matches (unlike numeric filters there is no first-bad-cell error). A date becomes midnight (`_to_comparable_datetime`).
3. Measured forms accepted by Python here: "20260105", "2026-W01-1" (ISO week date), "2026-01-05 10:00", "2026-01-05T10", fractional seconds of more than 6 digits (truncated), "2026-01-05T24:00:00" (next day), "2026-01-05Z", offsets "+04:00". Refused: "2026-1-5", Arabic-Indic digits, "2026-01-05\n" (strip removes it in the engine path, so check this one again through `strip`).
4. Timezone: a cell with an offset parses to an AWARE datetime; the comparison with a naive value (or with another naive cell in `is_earliest`/`is_latest`'s `min`/`max`) raises TypeError inside the engine, which the step runner may or may not turn into a TransformationError: the coder must measure what the engine does and the store must refuse by name where the engine crashes or raises.
5. Error cells (`is_cell_error`) never reach the store (CSV text cells); `date_*` operators return False for them in the engine anyway.
6. `is_earliest`/`is_latest`: rows whose parsed datetime equals the minimum (or maximum) over ALL parsed cells; empty result when no cell parses; ties keep every row; original order kept.

Design (to be attacked). Same shape as the numeric filters: `plan_step(..., facts=None)` answers `PlanNeedsFacts` for the six operators after the usual pre-checks (value must parse with the engine's own `_parse_row_date_or_datetime`, else the engine's text; `parameter` refused as for the other operators); a job reads facts on the previous derived table; `plan_step(..., facts=facts)` gives SQL or a named refusal.
- SAFE grammar (regexp_full_match, never `$`): `^[ ]*[0-9]{4}-[0-9]{2}-[0-9]{2}([ T][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]{1,6})?)?)?[ ]*$` plus a range check done in SQL with `TRY_CAST(... AS TIMESTAMP)` NOT NULL (invalid dates such as 2026-02-30 and year 0000 must be classified as not parseable, like the engine; the coder measures where DuckDB and Python disagree). Facts: count of non-empty cells; count matching the safe grammar; the odd cells (non-empty, not safe) streamed in `__rn` order, each parsed with the engine's own function, counting the parseable ones ("exotic") and capping a run as for the numeric facts. An odd cell that does NOT parse is dropped by both engine and store (no error, no refusal). An odd cell that parses (week dates, "20260105", offsets, "T10", 24:00, "Z") makes the column REFUSED by name ("the column holds dates in a form the store cannot compare exactly yet"), including every cell with an offset or Z (aware versus naive).
- SQL for the four operators: `CASE WHEN empty OR NOT safe THEN false ELSE CAST(trim(c) AS TIMESTAMP) <op> <literal> END` (never TRY_CAST for the safe cells so a stale fact fails loudly; the safe-grammar test in the same CASE; the value literal is the engine's parsed value formatted with microseconds, refused by name if it carries an offset or an unusual form). `is_earliest`/`is_latest`: `... = (SELECT min/max over safe cells)`, empty result when no safe cell; the renumbering template of the row select as for the other row filters.
- Model-type rule: date operators on a number-typed column are allowed (the engine decides from content; a number cell is not a date, so the result is an empty table, the engine's answer); no model-type refusal. Decide with the coder whether a date-typed column in the store (text cells from the CSV) needs anything else: model types are bookkeeping only.
- Format 91 (empty `_migrate_v90_to_v91`), validator rows for the six operators (value must pass the engine's date reader; no value for `is_earliest`/`is_latest`), older builds refuse by UnsupportedProjectVersion. Filter dialog: a third operator group "Dates": "is before", "is after", "is on or after", "is on or before", "is earliest", "is latest" (the last two hide the value field), 22 entries in total.
- Proof first (tools/pq_plan_diff.py) with a generator over: every safe form, invalid calendar dates, year 0000 and 9999, leap days, the odd forms of point 3 (parseable and not), offsets and Z mixed with naive cells, whitespace around, tabs, empties, spaces-only, values in several forms, ties for is_earliest/is_latest, all-unparseable columns (empty result), chains after row-dropping steps; floors per operator and per refusal kind; report-only 1,000,000-row run.
- Questions for the attack: is TRY_CAST AS TIMESTAMP in DuckDB exactly equal to the engine for the safe grammar (leap seconds "23:59:60", "24:00:00", fractional digits, year range, 12 or 24 hour forms); can a cell match the safe grammar and still parse differently or fail in Python (calendar validity, `fromisoformat` of "2026-01-05 10:00:00.5"); what does the engine do on aware-versus-naive TypeError (crash or wrapped error) and what must the store answer; Python-version dependence (3.11 versus 3.14: which safe cells parse on both; should the store refuse forms that only newer Pythons accept, and what does the app's minimum Python say); is `is_earliest`/`is_latest` exact when an odd parseable cell exists (refuse) or an odd unparseable cell exists (ignore); is the smallest first slice the four value operators without is_earliest/is_latest.

### 12.1 Outcome of the Team-Thinker attack (TASK 52: ACCEPT WITH CHANGES, 2026-11-30; where it differs from section 12, this section wins)
Measured with DuckDB 1.5.5 and Python 3.9.6, 3.11.15, 3.14.4, 3.14.6, 3.15.2 (no 3.10, 3.12 or 3.13 on this machine; the README says Python 3.10 or newer). Scripts: /Users/armaan/pbi_scratch/d2_review/t52x.
1. **Safe grammar tightened** (section 12's grammar was silently wrong: year 0000 is accepted by DuckDB and rejected by Python; hour 24 is accepted by DuckDB and by Python 3.14 but not by 3.11 or 3.9; fractions of 1, 2, 4 or 5 digits do not parse on Python below 3.11). Use, with `regexp_full_match` (never `$`): `^[ ]*(000[1-9]|00[1-9][0-9]|0[1-9][0-9]{2}|[1-9][0-9]{3})-[0-9]{2}-[0-9]{2}([ T]([01][0-9]|2[0-3]):[0-9]{2}(:[0-9]{2}(\.([0-9]{3}|[0-9]{6}))?)?)?[ ]*$` (year 0001 to 9999, hour 00 to 23, fraction exactly 3 or 6 digits, separator one space or uppercase T), and a per-row calendar check `TRY_CAST(trim(c) AS TIMESTAMP) IS NOT NULL` in the same CASE as the comparison. 0 mismatches against all five interpreters over 198,156 safe cells. A cell is "safe_ok" when both hold.
2. **Odd cells** (non-empty, not safe) are parsed by the engine's own `_parse_row_date_or_datetime` plus `_to_comparable_datetime`, cached per distinct cell, classed unparseable (ignored: the engine never raises on them), naive, or aware (tzinfo not None). There is no natural stop (an unparseable odd cell is ignored), so every odd cell is read; the loop must check the cancel flag; the run cap bounds the number of odd cells scanned, with a named refusal beyond it. Facts carry three counts: safe_ok, odd_naive, odd_aware. naive_total = safe_ok + odd_naive; aware_total = odd_aware. Measured cost: 1,000,000 distinct non-date strings parse in 0.34 s; the DuckDB facts take milliseconds.
3. **Aware versus naive is an engine ERROR, not a refusal.** The engine raises a raw TypeError (not wrapped) with the text `can't compare offset-naive and offset-aware datetimes` (same on 3.9 to 3.15). Value operators with a naive value: any aware cell raises wherever it sits; with an aware value (the validator accepts "2026-01-06T00:00:00Z"): any naive parseable cell raises; is_earliest/is_latest: a mix of naive and aware parseable cells raises. By the tool's rule the plan must carry the engine's text (`expected_error`), and a named refusal there is a difference. Aware cells are only those with a time part plus Z or an offset: "2026-01-05Z" and "2026-01-06+04:00" parse to NAIVE datetimes. Python accepts any single separator between date and time and strips Unicode whitespace around.
4. **Ordered rules, four value operators** (prototype q7.py: 900 random columns, 0 differences): (a) the engine's step validation (value must parse, no `parameter`; the engine's text); (b) column exists, header refusals; (c) `facts=None` gives PlanNeedsFacts; (d) parse the value to a comparable datetime v; (e) v naive: if aware_total > 0 the TypeError text; else if odd_naive > 0 a named refusal ("the column holds dates in a form the store cannot compare exactly yet"); else SQL; (f) v aware: if naive_total > 0 the TypeError text; else if aware_total > 0 a named refusal; else an empty result; (g) SQL `CASE WHEN regexp_full_match(c, SAFE) AND TRY_CAST(trim(c) AS TIMESTAMP) IS NOT NULL THEN CAST(trim(c) AS TIMESTAMP) <op> CAST('<literal>' AS TIMESTAMP) ELSE false END` through the usual renumbering row select; the literal is `_to_comparable_datetime(v).isoformat(sep=" ", timespec="microseconds")` from the engine's parsed value, never from the text.
5. **is_earliest / is_latest:** (a to c as above; the value must be empty); (d) naive_total > 0 and aware_total > 0: the TypeError text; (e) else odd_naive > 0 or aware_total > 0: named refusal; (f) else SQL: rows whose cell is safe_ok and equals `(SELECT min or max over safe_ok cells)`; empty when no safe cell. Ties keep every row, original order.
6. **Model-type rule confirmed:** the engine decides from content; no model-type refusal. A number-typed column with an 8-digit valid date cell is a date cell for the engine (the store refuses it as an unusual form, allowed). The app's own type detection types YYYYMMDD integer columns, ISO week dates and "...T...Z" timestamps as date or datetime: such columns are refused by the date filters as unusual forms (usability limit, loud; a later optional slice can evaluate the distinct odd cells in Python and send the matching ones as an IN-list).
7. **Also needed:** the project validator learns the six operators in the controller slice (the four value operators need a value the engine's date reader accepts; `is_earliest`/`is_latest` need none and join `STORE_FILTER_OPERATORS_WITHOUT_VALUE`, which drives the dialog's value field); the Filter dialog shows a value hint ("yyyy-mm-dd or yyyy-mm-dd hh:mm[:ss]"); the proof tool's exemption for date operators (refused where the engine raised) goes; the proof generator and mutants as listed by Team-Thinker (year 0000, hour 24, fraction digits, aware or naive rules removed, "Z" treated as aware, odd_naive ignored for earliest).
8. **Slices:** S5a = all six operators in the plan and the proof tool (facts function shared; no controller, no format, no UI); S5b = controller commands (facts job with the cancel flag in the Python loop), project format 91, the dialog group "Dates" (22 entries), labels, status texts. One format bump for all six operators.


### 12.2 Outcome of the Team-Thinker review of S5a (TASK 54: CONDITIONAL PASS, 2026-11-30; where it differs from 12 and 12.1, this section wins)
1. **Run cap (finding F1, required).** The first S5a cap counted every unusual non-empty cell and stopped after 100,000, so a column with more unusual cells than that could get the named run-cap refusal where the engine raises the aware-versus-naive TypeError because of a cell beyond the scanned prefix. Decision: (a) the odd-cell scan reads DISTINCT unusual cells (the SQL groups them; the reader needs only whether a naive or an aware unusual cell exists, so the order and the multiplicity do not matter), and the cap counts DISTINCT unusual cells, raised to 1,000,000 (Team-Thinker measured 0.34 s to parse 1,000,000 distinct strings; the coder measures memory). Placeholders such as "-" or "N/A" repeated 100,000 times then cost one cell (finding F3). (b) Beyond the distinct-cell cap the store still cannot know what the unscanned cells are. This case is a written, narrow exception to the master rule: the plan returns the run-cap refusal even where the engine raises the TypeError because of an unscanned cell. It is loud (named refusal, no rows, no step), it needs more than 1,000,000 distinct unusual cells, and the engine's own answer there is also a failure. The proof tool treats it as its own status (cap refusal where the engine raised), believed only when the tool's own count shows more distinct unusual cells than the cap, never counted as `same`, and the capped sweep mode (a small cap override passed down to the plan and the facts) reports it separately; a cap refusal where the engine SUCCEEDS stays an allowed named refusal. When the scan did reach the cap but the scanned cells already prove the TypeError, the plan still returns the TypeError (certain in every row order, measured).
2. **Model-type rule on the app path (finding F2, for S5b).** The engine's `column_types_after_steps` refuses a date operator (the six, and the clauses of an advanced filter) on a column whose known type is "text" with the text "Date filter on column '<c>' requires a date or datetime column. Place it after a type conversion." (the rule only fires for a column in `known_type_columns`). The earlier statement that the engine has no model-type rule (12.1 point 6) and the S5a HANDOFF open limit that says the check never fires for a store table are wrong, because the proof tool compares through `apply_transformations`, which does not apply it. Decision for S5b: the store path follows the engine. The controller's UI-thread pre-check applies the engine's own rule (call the engine function the small-table path uses, with the store table's model types; measure how the small-table path does it today and use the same function, so the text is the engine's) before any job; a date filter on a text-typed store column is refused with that text; number-typed and date-typed columns are accepted. Until convert_type exists for store tables a text-typed column cannot be filtered by date: this is stated, loud, and the same as a small table.
3. **Smaller items, done in the S5a fix pass 2:** the reader ignores a cancel flag that is already set when there are no unusual cells (add the check before the counts and a test); generator pools added (Unicode whitespace around dates, comma fraction, offsets "+0400", "+04", "-00:00", lowercase z, 7 to 9 digit fractions near rounding, value "2026-01-05 "); the "stale facts fail loudly" wording is dropped (with the CASE, stale facts never fail; tables are immutable).

### 12.3 Outcome of S5a and S5b (merged 2026-11-30)
Team-Thinker TASK 55: PASS, two optional findings not fixed and recorded as open limits: (A1) the proof tool's status for a cap refusal where the engine raised the TypeError believes any such case once its own count of distinct unusual cells is over the cap; it cannot tell whether the scanned prefix already proved the TypeError (three plan mutants that return the cap refusal too early are not caught by the floors). It matters only if the cap is reachable; today `DATE_RUN_CAP` (1,000,000) equals the row limit of the store import, so a column cannot hold more distinct cells. If the row limit is ever raised, fix the tool first (believe the exception only when the tool's own classification of the first cap + 1 cells does not already prove the TypeError). (B1) After rename_column or duplicate_column of a text-typed column the small-table path accepts a date filter on the new name (the engine rule looks only at original names) while the store refuses with the engine's text (it calls the engine function with the derived table's model types). A named refusal where the engine succeeds, so allowed. A later slice may pass the earlier steps and the source types to match exactly. Also noted: `store.execute(odd_sql LIMIT cap+1)` returns every row as a Python list, about +200 to +300 MB at 1,000,000 distinct unusual cells; a streaming read would remove it.

## 13. Slice E2b: convert_type on store tables (DRAFT by a read-only design agent 2026-11-30, to be attacked by Team-Thinker before any coder starts; empty-cell and `cell_to_text` points are not yet measured)
Why: the engine refuses a date filter on a column the app types as text ("Date filter on column ... requires a date or datetime column. Place it after a type conversion."), and the app types any column holding one unreadable cell as text, so store columns cannot be date-filtered until a store convert_type exists.
1. **The engine rewrites cells.** `_convert_value` (transformations.py about 4098-4140): whole_number is `int(_int64_number_text(_parse_number(s)))` (Decimal of the stripped text, finite, rounded half-even, int64 only); decimal_number keeps `str(Decimal)` (zero collapses to "0" or "-0", "1e3" becomes "1E+3"); boolean is strip().casefold() in {true,false}; date is `date.fromisoformat` else `datetime.fromisoformat(s.replace("Z","+00:00")).date()`; datetime is `datetime.fromisoformat`; time is `time.fromisoformat`; text goes through `cell_to_text`; any leaves the cell; "number" is an alias of decimal_number. The engine does NOT raise on a bad cell: `_convert_column` (about 3846-3870) stores a `PowerQueryCellError` with the text "Error: Cannot convert value X in row N of column C to T." (N 1-based in the step input). A None cell passes through; an empty string is an error for every non-text type unless the CSV reader gives None (measure first).
2. **Reference text rule gap.** `cell_to_text` writes "TRUE"/"FALSE" and isoformat with a `T`; the proof tool's `_rows_text` (tools/pq_plan_diff.py about 465) uses `str()` ("True", a space in datetimes). Step zero: pin one rule (recommended: `cell_to_text`, the engine's text boundary) and move `_rows_text` to it; for text, numbers and dates the two agree today.
3. **Exact in S-a (proposal):** date, datetime (input: the S5 safe grammar; date outputs YYYY-MM-DD; datetime outputs YYYY-MM-DDTHH:MM:SS[.ffffff], fraction of 3 digits padded to 6, date-only padded to T00:00:00); whole_number (`^[ ]*[+-]?[0-9]{1,18}[ ]*$`, `CAST(trim(c) AS BIGINT)::VARCHAR`, drops "+" and leading zeros, "-0" becomes "0"); decimal_number (`^[ ]*[+-]?[0-9]+(\.[0-9]+)?[ ]*$` with a length cap; trimmed text with a leading "+" removed; the all-zero case gives "0" or "-0"; decide on leading zeros); boolean (lower(trim(c)) in true/false, written TRUE/FALSE); text and any (identity; allow as a model-type-only step or refuse "already text"). **Refuse by name:** any cell that would error (empty, bad grammar, int64 overflow: the engine succeeds with error cells, so a named refusal is allowed); fractional or exponent forms for whole_number (half-even versus DuckDB half-away); exponent, underscore, Unicode-digit and `.5` forms for decimal_number; offsets and aware datetimes (S5 odd-cell classifier); time, convert_type_using_locale, "number" as a separate path.
4. **Facts and SQL:** `PlanNeedsFacts` first as in S5; a `ConvertFacts` in pq_facts.py (counts of empty, safe-ok and distinct odd cells, odd cells classified in Python by the engine's own `_convert_value`, reuse of the S5 distinct scan with the cancel flag). Rule: any cell that errors (empty, safe-fail, odd-fail) is a named refusal; an odd cell that parses is an "unusual form" refusal; otherwise the usual row-select template with `CASE WHEN safe THEN <cast>`, order column kept and renumbered.
5. **Proof tool:** per type every safe and odd form, int64 edges, signed zeros, trailing zeros, whitespace and tabs, empties, spaces-only, the S5 date forms, booleans in mixed case, a retype to the same type; chains convert then sort, filter, remove_duplicates, trim_text, replace_value, and convert then convert; compare header and row text under the pinned rule and the error text where the engine raises; floors per type and per refusal kind; mutants (half-up for half-even, fraction not padded, "True" for "TRUE", leading "+" kept, "-0" not normalised, empty cell accepted, odd cells ignored).
6. **Controller and menu:** `convert_type` in `_STORE_STEP_KINDS` (controller.py about 10420), the command takes a column and a type from a combo; `_store_step_model_types` (about 11101) sets `types[column] = canonical_column_type(step["type"])`; text to date or datetime unlocks date filters through the engine rule already applied by the pre-check; a test: text column, date filter refused with the engine's text, convert, date filter plans. Trim/Clean/Replace refusals on non-text columns then apply after a convert, as the engine does.
7. **Format 92:** empty `_migrate_v91_to_v92`, validator row `convert_type: {op, column, type}` accepting only the types the plan supports exactly (not "number", not "any"); `_SUPPORTED_OPS` equals the validator list (the plan-only set carries convert_type during S-a).
8. **Slices:** S-a = pin the text rule, plan, ConvertFacts, proof tool; S-b = controller, menu, format 92, validator, dialog. **Biggest risk: typed cells after a convert.** In the engine every later step sees Python objects; the store sees text. Steps already proven (sort, numeric and equals filters, remove_duplicates, replace_value) assumed text cells; a sort or an equality on a converted column can differ ("1.50" and "1.5" are equal as Decimals, not as text; typed date sorts differ from text sorts). The proof must chain these steps after a convert; any step that does not hold is refused by name on a converted column, using the model type.
9. **Attack list for Team-Thinker:** the reference text rule; empty-cell handling and whether refusing every error cell makes the feature useless on real data (a date column with blanks is the likely need: can the engine's exact "Error: ..." cell text be reproduced, or must blanks be refused); leading zeros, "+", "-0" in decimal_number; half-even rounding; the int64 boundary; chain-after-convert; whether `date` of an aware datetime keeps the local date (engine does `.date()`, no conversion; test "2026-01-05T23:00:00-05:00"); Python 3.9, 3.11 and 3.14 grammar differences; stale model types after Save As, reload, project round trip.

### 13.1 Outcome of the Team-Thinker attack (TASK 56: ACCEPT WITH CHANGES, 2026-11-30; where it differs from section 13, this section wins)
Measured with the engine on a copy of main and the proof tool's `check_step` (scripts: /Users/armaan/pbi_scratch/d2_review/t56x).
1. **Facts of the engine.** CSV cells reach convert_type as "" strings, never None. `_convert_value` makes an error cell (text "Error: Cannot convert value <repr(cell)> in row <N> of column <repr(column)> to <canonical type>.", N = 1-based position in the step input) for "" and every unreadable cell of date, datetime, whole_number, decimal_number, boolean; text and any are identity. Blanks do NOT make the app type a column text (only non-blank unreadable cells do), so a column that needs a convert normally holds junk cells. The draft's claim that typed date sorts differ from text sorts is wrong (equal on clean columns; only error cells break a sort).
2. **Reference text rule.** Pin `cell_to_text` and move `_rows_text` of tools/pq_plan_diff.py to it (str() gives "True" and a space in datetimes); do it before any typed row is compared.
3. **Slices.** E2b-1: convert to text only (identity; type change only), the generic model-type persistence, format 92 with an empty migration, validator row (canonical types only, not "number" or "any"), `_SUPPORTED_OPS` and the project list together, controller command and a "Change type" menu entry for Text. E2b-2: date, datetime, whole_number, decimal_number, boolean with error cells. E2b-3: optional lifts of the later-step refusals.
4. **Persistence (required, measured stale).** A convert writes the new type into BOTH `store["column_types"]` and the model table `column_types` of the same `next_project` (a remap like rename); `build_derived_record` and the validator are extended; test: set type, save, close, reopen, the type is kept; undo restores it. Today `_store_step_model_types` only sets the live candidate: a saved and reopened project reads the old type.
5. **Conversion rules (E2b-2; prototype 0 differences on 448 cells x 5 types, 5 interpreters agree on every safe form).** Safe input per type and exact text out: date `substr(trim(c),1,10)` after the S5 safe-and-calendar test; datetime `CAST(trim(c) AS TIMESTAMP)` written `YYYY-MM-DDTHH:MM:SS` plus `.ffffff` only when the microsecond is not 0, year zero-padded to 4; whole_number `^[ ]*[+-]?[0-9]{1,18}[ ]*$`, `CAST(CAST(trim(c) AS BIGINT) AS VARCHAR)`; decimal_number `^[ ]*[+-]?[0-9]{1,30}(\.[0-9]{1,30})?[ ]*$`, sign kept, leading zeros dropped ("007" gives "7"; ".5" and "5." are odd forms and refused), trailing zeros kept, an all-zero value gives "0" or "-0" (the 30-digit cap keeps the engine's float underflow and overflow rules out of reach); boolean `^[ ]*(true|false)[ ]*$` case-insensitive, written TRUE or FALSE. Everything else non-empty and not safe is classified in Python by the engine's own `_convert_value` (distinct cells, cancel flag, cap as S5): parses gives the named refusal "unusual form" (aware offsets, YYYYMMDD, week dates, underscores, Unicode digits, fractions for whole_number); fails gives an error cell. NULL stays NULL.
6. **Error cells reproduced.** An error cell is `'Error: Cannot convert value ''' || c || ''' in row ' || (__rn+1) || ' of column ' || <repr(column) computed in Python> || ' to <type>.'` for a cell that is printable ASCII without ' and \ and at most 120 characters (blank included); any other error cell is a named refusal (the engine succeeds with an error cell). Never apply the convert to a column already converted (named refusal) until E2b-3.
7. **Later steps on a converted column.** Key on "converted" computed from the step log (replay rename, duplicate, remove, keep, reorder; no new persisted bit), not on the model type (an inferred date column holds raw text for the engine). Allowed exactly: rename/duplicate/remove/keep/reorder columns, keep/remove top rows, remove_blank_rows, the six date filters, sort and is_blank/is_null filters on a converted column WITHOUT error cells, numeric filters on converted whole_number and decimal_number WITHOUT error cells, remove_duplicates except a decimal_number key column. Refuse by name (model type plus converted): numeric filters on converted date, datetime, boolean, time; remove_duplicates with a converted decimal_number key; and on a converted column that holds error cells (counted by a facts query for the "Error: Cannot convert value" prefix, unambiguous because a typed canonical cell never starts with it): sort, numeric filters, is_blank-family filters. trim, clean, replace, equals, contains stay refused by the existing non-text rule.
8. **Proof.** Add to the tool the chains of the review (convert then every merged step, clean and with error cells, all five types, aware and naive datetimes, decimal ties), compared under `cell_to_text`; floors per type and per refusal kind; mutants: zero fraction padded, leading zeros kept, "TRUE" as "True", leading "+" kept, decimal cap removed, error cell text built without the row number, converted tracker ignoring rename or duplicate.
9. **Not in this section.** time, any, convert_type_using_locale, aware datetimes (a later S5-style odd-cell slice), the convert-again chain, export and DAX consumers of a converted column (not checked by Thinker: measures reading a converted store column, export of error cells, table stats).

## 13.2 Slice E2b-2b: wiring convert_type for date, datetime, whole_number, decimal_number and boolean (design draft by a read-only design agent 2026-11-30, attacked by Team-Thinker TASK 61: ACCEPT WITH CHANGES; where this section differs from the draft, this section wins)

The full draft is /Users/armaan/pbi_scratch/briefs/E2b2b_design_draft.md (call sites with file:line, the measured later-step table, the menu, the tests). Team-Thinker confirmed the call-site list and the first blocker (a plan that needs facts is turned into "Convert to <type> is not available for store tables yet" at controller.py:10748; the already-text check at 10751 must become target-specific), and measured that wiring the five types through the real controller works for clean columns (types, save and reopen, undo and redo, row numbers after sort, filter, remove-top, dedupe and remove-column: 30 of 30 same).

Changes to the draft (numbered as in the TASK 61 report):
1. Master rule: a named refusal is allowed only where the engine succeeds. Where the engine raises, the store must give the engine's own text or the exception must be written down. Cases: every filter operator and sort on a column with error cells (the engine raises "Cannot evaluate row N of column 'c': " plus the cell text without its "Error: " prefix, for the first error row; cheap to reproduce from the minimum `__rn` of a cell starting with the error prefix) and numeric filters on converted date, datetime and boolean columns (the engine names the typed Python value in its text: a written exception, or reproduced). The proof tool needs an explicit allowed case "refused by name, believed only where the engine raises".
2. Error-column refusals are complete only with: dedupe whose key (or whole table, for the no-list form) holds a converted column with error cells; the text operators; convert to text after a convert when the column holds error cells.
3. Dedupe: refuse remove_duplicates when the key (or the whole table) includes a converted decimal_number column (decimal is wrong on all 9 layouts measured) or a converted column with error cells. Normalising decimals in the plan is a later slice.
4. Tracker: a convert to text of an UNTRACKED column is not marked (text then convert equals a direct convert for all five types, measured), so converts already in format 92 projects do not block later ones. A tracked column stays tracked after a convert to text. rename moves the entry, duplicate copies it, remove drops it, keep keeps only listed names, every other step leaves it; names are exact. Error cells are counted on the previous table at each later step (not "ever had errors").
5. F4: the date, numeric and sort readers already have real interruption tests (tests/test_controller_store_date_failures.py:580, numeric_failures:430, sort_failures:416); the convert reader copies the watcher and reuses those helpers (move `_register_signal`, `_slow`, `_count_ctas` into a support module).
6. Consumers (blocking for error cells): measures over a converted column with error cells differ from the small-table path (COUNT 5 against 3; DISTINCTCOUNT 2 against 3). Clean converted columns agree on all 9 measures measured. Error cells must not reach users until measures and reports over such a column are refused or corrected; the gate is lifted only after that.
7. Split (replaces the draft's): E2b-2b-1 tracker only (pure function and unit tests, no behaviour, no format bump); E2b-2b-2 controller with a clean-only gate, validator rows and format 93 together; E2b-2b-3a consumer protection and all error-column refusals or reproductions of items 1 to 3 (not user-reachable); E2b-2b-3b lift the gate; E2b-2b-4 menu, shipped together with 3b and never alone. Reason: clean-only conversion has little user value (one junk cell makes a column infer as text; blanks only keep it typed), so the menu waits for 3b. No half-wired path is user-reachable before the menu ships.
8. Menu: `storeUndoChanged` is not a reliable signal for "converted set changed" after reopen, reload or close; add a dedicated notify property and test open, undo, reload and close. Five new items move Undo from position 17 to 22: the position constants (store_value_menu_support.POSITIONS) and the undo, value-menu, value-dialog, sort-dialog and convert-menu tests change.
9. Status text: count cells that start with the error prefix in the new table, not `empty + (non_empty - safe_ok)`.
10. Open limit: existing measures on a converted column silently become blank (store "None", small path "—"), as already in E2b-1.

Answers: the log-based tracker is enough; allow convert to text after a convert only when the column holds no error cells; Python 3.11, 3.14.6 and 3.15 gave identical engine results on 12,000 safe-grammar cells (3.10 not installed here); reload clears `derived`, so a reloaded column is typed again by the app, wanted for all five types. Not checked: Save As, report visuals and export over converted columns with error cells, Python 3.10, the seeded sweeps for sort, numeric filter and dedupe on converted clean columns at large sizes (the proof tool must run them in 2b-2).

## 13.3 Live Power BI check of convert cells (2026-11-30, Team-Planner)

Power BI Desktop was open in the guest (PBIDesktop and msmdsrv up). 45 single-cell Power Query expressions of the form `Table.TransformColumnTypes(#table({"c"},{{"<text>"}}),{{"c", <type>}}){0}[c]` were asked of Power BI headless with `tools/m_oracle_diff.py` (nothing saved; the scratch table was checked gone afterwards; 3 cases with 17+ digit numbers were left out on purpose because the tool's guard refuses them as hang risks) and compared with the engine's `evaluate_to_text`. Cell forms: date (7), datetime (10), whole number (9), decimal (8), boolean (11 minus 0). Files: `/Users/armaan/pbi_scratch/live_check/` (in.json, out.json, make_probe.py).

Result: 45 cases, 33 same, 12 different.
- All 25 whole number, decimal and boolean safe cases are the same as Power BI, including `" 5 "`, `"1.5"` to whole number (rounds to 2), `"1,000"` to decimal, `"NaN"`, `""` (null) and the failures (`"abc"`, `"1"`/`"0"`/`"yes"` as boolean).
- Date `2026-01-05`, datetime `2026-01-05 10:00:00`, `...T10:00:00` and date-only text to datetime: same.
- 10 of the 12 differences are engine refusals by name ("not supported by this engine yet": fractions of 1, 2, 4, 5 digits, an aware datetime, `01/05/2026`, `2026-02-30`, hour 24, an offset, `" true "`). The store follows the engine, so these stay refused or counted as unusual. Fractions of 3 and 6 digits are refused by the engine here but safe in the store grammar: check against 13.1 (the engine refusal is for the one-call M evaluator, the store converts them exactly; Power BI agrees with the store on both: `.123` gives `.1230000`, `.123456` gives `.1234560`).
- 2 of the 12 are REAL contradictions: the text `2026-1-5` and the text `20260105` to date. Power BI gives the date 2026-01-05; the engine raises "We couldn't parse the input provided as a Date value" (a wrong answer, not a refusal).

Consequence for the plan (blocks slice 3b, the lift of the clean-only gate): the store writes an error cell for a cell the engine cannot convert, so for `2026-1-5` or `20260105` it would write an error where Power BI shows a date. The clean-only gate of E2b-2b-2 refuses all such columns, so nothing wrong is reachable now. Before 3b lifts the gate: either (a) the engine's date parse learns these forms (an M-engine slice, with Power BI answers saved and locked), or (b) the store treats any text that Power BI accepts but the engine rejects as an unusual form and refuses by name. Team-Thinker must list which more forms (month/day with one digit, eight digits, other separators, datetimes of the same kinds) Power BI accepts, using the same headless probe, before 3b is designed. Not measured: the guest's date locale is en-US; other locales; datetimes with offsets beyond the two cases; the Windows time zone shifts an aware cell (`...Z` gave 15:30 in the guest).

## 13.4 Team-Thinker TASK 64P outcome: the step engine disagrees with Power BI on convert cells (2026-11-30)

Live probe, Power BI Desktop in the guest (en-US), 381 text forms x 5 targets = 1,905 expressions, headless, nothing saved, model left with 0 tables. Files: `/Users/armaan/pbi_scratch/d2_review/t64x/` (ALL_ROWS.tsv, rows64.json, forms.py, compare64.py, store64.py).

Corrections to 13.3: the one-call M evaluator (`evaluate_to_text`) refuses every datetime fraction by name; the pq step engine (`apply_transformations`, `_convert_value`) converts fractions of 1 to 6 digits exactly like Power BI. 7 or more digits differ (Power BI keeps 7 and rounds the 8th, the engine truncates to 6); the store refuses all of them. The store converts exactly the 0, 3 and 6 digit fractions and refuses the rest, so the 13.3 refusal list came from the M evaluator and does not describe the store.

Counts, step engine against Power BI: 1,639 same (1,408 both error, 231 both equal values); 187 engine error where Power BI gives a value (43 of them null); 72 engine value where Power BI errors; 7 both values but different (7+ digit fractions and four forms ending in Z; the guest runs at +05:30). The store writes the engine's cell for 173 of the 187 and refuses the other 14 (non-ASCII); of the 72 it refuses 64 and CONVERTS 8 (date from datetime text in its safe grammar: `2026-01-05 10:00`, `...10:00:00`, `T` forms, `.123`, `.123456`, `.000`, `.000000`; Power BI errors, the store writes 2026-01-05). Where the store converts and Power BI also converts: 113 of 121 equal.

Main findings:
1. Blank cells: Power BI gives null for `""` and whitespace-only text (spaces) when converting to whole, decimal, boolean, date and datetime (also through Csv.Document input), the engine and store write "Error: Cannot convert value ''". 23 of the 187. Also the text `null` and `NULL` give null in Power BI for all five types.
2. Forms Power BI accepts and the engine rejects (144 without the nulls): day/month and month-name dates, 12-hour AM/PM datetimes, thousand separators (`1,000`), currency (`$5`), percent (`5%`), parentheses (`(5)`), trailing sign (`5-`), `NaN` as decimal, time-only text as date.
3. Date from datetime text: both engine and store give a date, Power BI errors (41 date probes; 8 in the store's safe grammar).

Consequences (decided by Team-Planner, subject to Team-Thinker's attack):
- The clean-only gate of E2b-2b-2 stays and now has a second job: it also refuses blanks. Slice 3b (lift the gate) is BLOCKED until the engine/store match Power BI on these three findings. Nothing reachable by users today writes a wrong cell on store tables (the plan/controller path has no menu).
- The master rule "engine answer is the reference" is not enough for convert: Power BI is. The fix lives first in the engine (small tables use it today, see the open check below), then the store follows. Order of work: (a) real-app check on the small-table path for blank cells and date-from-datetime (Team-Thinker TASK 65); (b) engine design slice: blank/whitespace/`null` text give null, a date convert refuses or errors on text with a time part, locked with saved Power BI answers; (c) store: facts treat these cells like the engine; (d) a store refusal by name for the families Power BI accepts and the engine rejects (item 2) until a locale-aware parse exists; (e) then 3a and 3b.
- Not measured: other locales, time zones, 17+ digit numbers (guard), Save As.

## 13.5 Team-Thinker TASK 65 outcome and the new order (2026-11-30)

Measured (same CSV through the real app path and through Power BI with the exact M the app writes, no culture; probes in `/Users/armaan/pbi_scratch/d2_review/t65x/`):
- The small-table app imports a blank field as `""`. After Change type the grid, model and DAX show null for every unconvertible cell (the grid hides errors through `_model_candidate_with_format_errors_as_blank`). Blank, spaces and `null` therefore match Power BI in the grid. Only the Power Query preview shows a red error cell where Power BI has null, and Remove errors / Keep errors after a convert behave differently (the engine drops blank rows, Power BI keeps them). `test_home_file_workflows::test_typed_values_and_remove_errors_survive_apply_reopen_and_refresh` locks that behaviour.
- The small-table app is WRONG TODAY in the grid for (1) date from text with a time part (app shows a date, Power BI shows an error; hit by every datetime export converted to Date) and (2) forms Power BI accepts and the engine rejects (app shows null, Power BI shows a value: `1,000`, `$5`, `dd/mm/yyyy`, month names).
- Culture: the M the app writes names no culture, so Power BI uses the document locale. 174 cells x 6 cultures: dd/mm against mm/dd dates, `1,000` (1 in de/fr), `$5` (error outside en-US) and `1.000,50` have no single Power BI answer. Culture-independent forms (`5-Jan-2026`, `Jan 5 2026`, `2026-1-5`, `2026/01/05`, `20260105`, `(5)`, `5-`, `5%`) give one answer in every culture tested.
- Changing the engine so that blank, whitespace and `null` text give null and a date convert refuses a time part breaks 99 existing tests in 11 files (all pass on main today), including the whole E2b-2a family (`test_pq_convert_fix1_cells` 25, `test_pq_store_diff_tool_d1b` 19, `test_pq_plan_diff_convert_types` 16, `test_pq_plan_convert_types` 15, others) and `test_transformations::test_convert_supported_types_keeps_null_and_turns_empty_text_into_error`. No locked parity item is touched (those are the DAX CONVERT batteries). The model-typing path in `transformations.py` (about line 3095) already maps `""`/None to None, so only `_convert_value` plus `store/pq_facts.py:419` and `store/parquet_source.py` would have to move together.

New order (replaces 13.4 order; Team-Planner decision, 3b stays blocked):
1. Slice F1 (store refuses by name, no engine change): the clean-only gate of E2b-2b-2 is made exact. Facts classify these families and the plan refuses each by name: blank/space cell, `null` text cell, date target with a time part, thousand separator, currency, day/month date, month-name date, AM/PM, percent, parenthesis negative, trailing minus. Only clean, culture-independent cells convert. Power BI answers: reuse `out_app2.json` and `out_cult.json` (en-US set; en-GB / ar-AE set). Tests prove each family is refused by name and nothing is written. This starts after E2b-2b-2 is merged (same files: pq_facts, pq_plan, controller gate).
2. Slice F2 (engine + store plan + facts + the 99 tests as one slice, with a Power BI answer freeze): blank, whitespace and `null` text give null; date convert errors on a time part; user-visible behaviour change, listed in HANDOFF. Needs Team-Thinker's attack of the design first. Open decisions inside F2, defaults chosen now so work never waits: the store keeps writing error text for non-convertible cells (the engine is the reference; app grid hides errors, store grid must too before 3b); culture stays unnamed in the M, so culture-dependent forms stay refused by name (no culture setting yet).
3. Then E2b-2b-3a (consumer protection, error-column refusals) and 3b (lift gate) and the menu 2b-4.
Open questions for the user (product decisions, defaults above apply until answered): should store tables write NULL instead of error text for non-convertible cells (matches what the grid shows today, loses Remove errors / Keep errors); should Change type write a culture into the M (exact dd/mm and thousand separators, needs a culture choice in the UI).

## 13.6 E2b-2b-P merged; Team-Thinker TASK 67 outcome; coder routing change (2026-11-30)

The proof tool now checks, on clean converted columns of all five types, every later step the plan lists as allowed (compared with the engine's one-call answer), plus two counted statuses: `known-refused-by-controller` and `engine-error-known`. Team-Thinker TASK 67: PASS as a tool-only slice. Merged as commit 41b28f2, full gate PASS (49,596 passed, 1 known racy test passed alone, 575 measures equal to Power BI, 831,798 answers replayed DIFF 0 CRASH 0).

Real finding: on a converted column the store compares the cell TEXT for `equals` / `not_equals`, the engine compares the value. Decimal: cells `1.5`,`1.50`, value 1.5, the engine keeps both rows, the store keeps one (every spelling of the value differs). Whole number: differs for non-canonical value spellings (`01`, `1.0`, `+1`, `-0`). Boolean: differs for the value `true` / `false` (the store holds `TRUE` / `FALSE`). Date and datetime: no difference found. Not reachable through the controller today, because `_store_value_step_type_refusal` refuses every value-comparing text operator on a column whose model type is not text. The real fix (value comparison in the store) belongs with slice F2.

Follow-ups from TASK 67 (none blocks the merge):
- W1 (production, small, bundled with F2 or 3a): the refusal keys on the model type, not on the converted-column tracker. A saved file whose column type says text for a converted column would let `equals` run on stored text and give the wrong rows. Refuse also when the tracker says non-text; make the validator compare step log and column types; add the edited-file case to a controller test.
- W2/W3/W4 (tool hardening, one later pass): value kinds with non-canonical spellings for whole number and an equals kind for boolean, counted as known-refused with the plan-level difference asserted; a sweep fails when a named refusal appears on an allowed clean step; floors count matching-value results, not just one `same` per label; relabel `convert_type:text` (the controller refuses a convert after a convert); add is_blank / is_null and the no-key-list duplicate removal; two chained later steps after a convert.

Coder routing: OpenCode's free usage limit was reached on 2026-11-30 (error "Free usage limit reached") while Antigravity's quota is out until about 2026-12-04, so Haiku (Team-Coder) codes slice F1 now, per the routing order. OpenCode and Antigravity take over again when their tokens return.

## 13.7 Slice F2 design draft (Team-Planner, 2026-11-30; to be attacked by Team-Thinker before any code)

Source of truth: the 1,905 live Power BI answers in `/Users/armaan/pbi_scratch/d2_review/t64x/ALL_ROWS.tsv` (en-US guest, +05:30; columns family, target, text, power_bi, step_engine, class). Mismatch classes against the step engine today: WRONG-A (engine error, Power BI value) boolean 7, date 48, datetime 67, decimal 33, whole 32; WRONG-B (engine value, Power BI error) boolean 1, date 41, datetime 14, decimal 8, whole 8; VALUE DIFFERS datetime 7.

F2 scope (smallest change that removes the two families that matter, both measured, both culture-independent):
- R1 (null text): in `_convert_value` (transformations.py, the step engine) a source that is empty, only whitespace, or the text `null` / `NULL` converts to null (no error cell) for whole_number, decimal_number, boolean, date and datetime. Open: other spellings (`Null`, `nUlL`) not measured; Team-Thinker must probe them before the rule is fixed. Text target unchanged.
- R2 (date from text with a time part): the DATE branch accepts only a pure date: `date.fromisoformat` on the stripped text restricted to the form YYYY-MM-DD; the fallback through `datetime.fromisoformat(...).date()` is removed. Check against all 41 WRONG-B date rows (week date `2026-W02-1`, zone-only `2026-01-05Z`, time forms, tab/nbsp variants) and against all date rows that are `same` today (none may change).
- Not in F2: forms Power BI accepts and the engine rejects (day/month, month names, AM/PM, `1,000`, `$5`, `5%`, `(5)`, `5-`): they stay errors in the engine and refused by the clean-only gate in the store (they need a culture decision, open question for the user). Datetime WRONG-B and VALUE DIFFERS rows are listed but not fixed here unless Team-Thinker shows R1/R2-style rules cover them with no other change.
Store follows the engine: facts count blank/whitespace/null cells as null cells, not as error cells (`empty` stays, but the converted cell is NULL); a date cell with a time part is a `fails` cell (error cell) instead of F1's refusal; the clean-only gate (E2b-2b-2) stays, so nothing user-visible changes in the store until 3a/3b; F1's refusal text then stays as the gate-time explanation or is retired in 3b.
Small tables (user-visible, listed in HANDOFF): the grid shows null (unchanged) for blank/space/`null` cells and now an error-or-null for date-from-time text exactly as Power BI; the Power Query preview shows null instead of a red error cell for blank cells; Remove errors / Keep errors after a convert no longer see blank cells as errors (Power BI keeps them as null). `test_home_file_workflows::test_typed_values_and_remove_errors_survive_apply_reopen_and_refresh` locks the old behaviour and must change with the slice.
Tests: about 99 existing tests in 11 files lock the old answers (TASK 65). They are updated in the same slice, each edit listed; the freeze: new Power BI answers are saved from the 1,905-row table as a locked battery for the step engine's convert (a replay test, like the DAX answers), so a later change that drifts from Power BI fails.
Order inside F2: (1) Team-Thinker attacks this design with the data (which rows change, which tests break, culture risks, grid path `_model_candidate_*` vs `_convert_value_using_locale`); (2) the coder implements engine + facts + plan + tests in one slice; (3) gate; (4) HANDOFF lists the user-visible changes.

## 13.8 F1 merged (TASK 68 PASS, gate PASS); F2 design corrected by Team-Thinker TASK 69 (2026-11-30)

F1 (store refuses a convert to date of text with a time of day): merged on main after Team-Thinker TASK 68 PASS (8 of 381 date probes changed, 0 regressions; 11 more time-part forms measured live, all Power BI errors) and the full gate PASS (49,702 passed, 575 measures equal, 831,798 answers replayed DIFF 0 CRASH 0). Minor points kept: refusal wording depends on DuckDB's sample order; over 1,000,000 distinct timestamps the cap sentence shows; the hour-24 guard on datetime is unproven on Python 3.14.4 (the calendar test also rejects those cells; Python 3.11 differs).

F2 corrections (all measured in Power BI by TASK 69; the 13.7 draft is superseded where they differ):
- R1 null cells, closed list. Text `null` in any letter case with any number of U+0020 spaces around it, the empty string, and strings of only U+0020 give null for whole, decimal, boolean, date and datetime. Not null (error): null padded with tab, no-break space or newline; `nil`, `None`, `nan`, `#N/A`, `n/a`, `-`, `(null)` and similar. Strings of only OTHER whitespace (the measured set U+0009-000D, U+0085, U+00A0, U+1680, U+2000-200A, U+2028, U+2029, U+202F, U+205F, U+3000) give null for whole and decimal ONLY; error for boolean, date, datetime. U+001C-001F, U+180E, U+200B-200D, U+2060, U+00AD, U+FEFF are not whitespace for Power BI. Python `str.strip()` must NOT be used for the null test (4 regressions on date rows); write the class explicitly. Decimal `NaN` stays a known difference (Power BI gives NaN, engine errors). The text target is unchanged.
- R2 date. After Python `strip()`, accept only `fullmatch` of `[0-9]{4}-[0-9]{2}-[0-9]{2}|[0-9]{8}` and then `date.fromisoformat`. Over all 381 date rows: 48 answers change (41 values to error, 7 errors to null), 0 regressions. The draft pattern without 8 digits would regress `20260105`.
- Datetime: R1 only. A regex gate for the 14 WRONG-B rows changes type inference (columns of ISO offset timestamps become text, 6 more tests fail): its own later slice with an inference decision. The 7 VALUE DIFFERS rows (7 to 9 digit fractions, Z forms) stay.
- Where R1 lives: NOT in `_convert_value` for every caller. `count_conversion_errors` and type inference use `_convert_value`; the deliberate test `test_type_detection_keeps_whitespace_only_values_as_text` locks that a column of `true` plus a blank stays text. Apply R1 in `_convert_column` (the convert step) and `_typed_rows_for_formula`, through one small helper, and leave inference alone.
- `_convert_value_using_locale` (`convert_type_using_locale`) is left as is; HANDOFF says so.
- Store: facts treat null cells (per type) as null cells: `non_empty` excludes them, `empty` counts them, `odd_sql` skips them (needs an explicit RE2 class for the whitespace set; `\s` is ASCII only); the plan writes a real SQL NULL for them (`WHEN col IS NULL OR <null cell> THEN NULL`); `has_error_cells` becomes `fails > 0`; the clean-only gate stops refusing `empty` (blank cells are the commonest case; still refuses fails); F1's time-of-day sentence becomes unreachable (the cell is a `fails` cell, gate sentence) and is retired. The proof tool's `cell_to_text(None) == cell_to_text("")` hides a store that writes an empty string where a real NULL belongs: its compare must tell None from "".
- Saved small-table projects re-run their steps on load, so with R2 a column converted to Date from timestamp text loads as errors in the preview and blank in the model; blank cells in a converted column change from preview error to null. No engine version exists per project, so no format bump helps: this is a user-visible data change and must be written in HANDOFF (a one-time notice on load is wanted; open product question for the user).
- Store project files: logs are never replayed, saved v93 store files do not change meaning; no format bump.
- Tests: 164 fail with the engine change alone (all in the files TASK 69 lists, none in DAX or parity). One branch, one merge, three coder tasks run one at a time: F2-1 engine + engine tests + a frozen Power BI battery (the 1,905 answers) + the 5 engine-level tests; F2-2 store (facts, plan, gate) + its tests; F2-3 proof tools + their tests. After F2-1 alone about 100 store-versus-engine tests are red, so F2-1 and F2-2 must be merged together after F2-3.

## 13.9 F2 merged (TASK 70 PASS, gate PASS) and the order after it (2026-11-30 night)

F2 (engine, store, proof tools; commits 3e515f7, 8245425, 639b4ca; one merge) is on main. Team-Thinker TASK 70 PASS: against 2,255 Power BI answers the engine changed on 195 rows, all now equal to Power BI, 0 got worse; the 184 known differences are listed exactly in `tests/pq_convert_answers.json` / `tests/test_pq_convert_power_bi_battery.py` (a later fix that closes one makes the test fail until the list shrinks). The Python null test and the DuckDB null test agree on 3,055 checks (casefold against lower proved identical for the word null over all Unicode scalars). Store against engine on tables with NULL cells: 30 of 30 converts equal with NULL kept apart from the empty string; 1,084 later steps over a converted column holding SQL NULL equal the engine (is_null, is_blank, sorts, dedupe, number and date filters, top rows, replace, trim, clean, rename and more); the only 8 differences are the known decimal dedupe (1.5 and 1.50, refused by the controller). Full gate PASS: 49,744 passed, 575 measures equal to Power BI, 831,798 answers replayed DIFF 0 CRASH 0.

User-visible on small tables (listed for HANDOFF): blank, spaces-only and `null` cells in a converted column are null (preview no longer shows a red error); tab/nbsp-only cells are null for whole and decimal, an error for boolean, date and datetime (as Power BI); Remove errors / Keep errors treat null as no error (as Power BI); date text with a time part is an error (preview red, model blank; COUNTA of such a Date column dropped 3 to 1 in the check); ISO week dates (`2026-W02-1`) are no longer dates, so a column of them infers as text. Saved small-table projects re-run their steps on load: a Date column converted from timestamp text silently changes (no crash, no dialog). A one-time notice on load is NOT built: product decision pending with the user.

Not changed by F2 (listed): `convert_type_using_locale` (the "Using locale" Change type) still gives errors for blank/null and a date for timestamp text (Power BI: null and error); decimal `NaN`; forms Power BI accepts and the engine rejects (day/month, month names, AM/PM, thousands, currency, percent, parentheses, trailing minus); the datetime gate (14 WRONG-B rows, 7 VALUE DIFFERS rows); the clean-only gate in the controller still refuses blank/null columns (`empty > 0`) and `fails > 0`; `CONVERT_DATE_TIME_PART_TEXT` is a dead constant (to retire).

Order from here (Team-Planner): (G1) proof-tool chains over columns that hold NULL cells (blank, spaces, `null` text) after a convert, all later steps of 13.1 point 7 incl. is_null / is_blank, controller path included, then the controller gate stops refusing `empty` (null cells); the 1,084 same measured by TASK 70 is the evidence that this is safe at plan level; (3a) consumer protection and the refusals for error cells (junk cells such as `abc` still become error text); (3b) lift the clean-only gate for error cells; (2b-4) the menu, after the decision about re-typing a converted column after reopen. Parallel and smaller: TASK 67 follow-ups W1 (refuse equals / not_equals by the converted-column tracker too, validator compares step log and column types) and W2 to W4 (tool hardening); retire the dead constant; HYG1 hygiene items wait for the user's answer on editing existing tests.

## 13.10 G1 merged (TASK 71 PASS, gate PASS) (2026-12-01)

G1a (proof-tool chains over converted columns that hold NULL cells; permanent) and G1b (the controller's clean-only gate no longer refuses `facts.empty`; `CONVERT_BLANK_OR_BAD_TEXT` reworded) are on main. Team-Thinker TASK 71 PASS: real controller path, 5 types x 3 seeds x 30 and 400 rows, 15 of 15 converts equal the engine with NULL kept apart from the empty string (SQL `IS NULL` counts equal, `= ''` count 0); save, close, reopen keeps cells, NULLs and types; 30 tables x up to 31 later steps, undo after each, 0 differences; a column with a blank AND an unconvertible cell is still refused by the gate sentence and nothing is written; 1,000,000 rows (750,000 blanks) converts in 0.13 s. Full gate PASS: 49,837 passed, 575 measures equal to Power BI, 831,798 answers replayed DIFF 0 CRASH 0.

Corrected limit: measures over a converted store column are no longer blank. Measures that run give the same value as the small table (COUNT, COUNTA, COUNTBLANK, SUM, MIN, MAX, AVERAGE for whole and decimal; COUNTA, COUNTBLANK, DISTINCTCOUNT, MIN, MAX for date; COUNTA, COUNTBLANK, DISTINCTCOUNT for boolean); others are refused by name (DISTINCTCOUNT on whole and decimal, CALCULATE on decimal, every measure that reads a datetime-typed converted column: large tables do not support datetime yet).

Seen, not blockers (for the menu and error-cell slices): the store grid shows an empty cell for NULL where the small-table grid shows "(null)"; CSV export writes datetime with `T` (store) against a space (small table) and boolean `TRUE` against `True`; the equals / not_equals refusal is keyed on the model type, not the converted-column tracker (TASK 67 W1); the re-typing dead end after reopen; `convert_type_using_locale`; the week-date inference change.

Reachability: still none. `convertStoreColumnType` and `convertActiveStoreColumnType` are called from QML only with "text" (DataView.qml:1473); `setColumnType` refuses store tables.

Next (Team-Planner): slice 3a is the error-cell slice (columns where an unconvertible cell such as `abc` becomes an error cell). Before a design is fixed, Team-Thinker inventories every consumer of a store column that can hold error text (grid, export, measures, filters, sort, dedupe, replace, convert to text, Remove errors / Keep errors, column quality counts) and compares two options with measurements: (A) keep writing the engine's error text and protect each consumer (faithful to Power BI, Remove errors / Keep errors work; more work), (B) write NULL for error cells (matches the grid, model and measures of the small-table path; Remove errors / Keep errors would need a refusal by name on store tables; much less work, loses information). Default until the user answers: A.

## 13.11 Team-Thinker TASK 72 outcome and the decision for slice 3a: option B, write NULL for error cells (2026-12-01)

Measured (Power BI guest en-US, and the real controller with the gate patched; probes `/Users/armaan/pbi_scratch/d2_review/t72x/`): a converted column with an unconvertible cell loads in the Power BI MODEL with a blank in that cell (COUNT, COUNTA, COUNTBLANK treat it as blank; docs/rea-power-bi-desktop-2.157.879.0.md:1034 agrees); only the QUERY layer keeps the error (`Table.RemoveRowsWithErrors` works, filters and sorts raise). Store tables have no query layer: Power Query transformations are refused for them (controller.py:2288, 6032), and Remove errors / Keep errors / Replace errors do not exist for them (`_SUPPORTED_OPS` pq_plan.py:35, `_STORE_STEP_KINDS` controller.py:10420). With the gate lifted and error text written (option A) the store gives wrong answers with no message: `is_null` family (errors count as "not null"), COUNT / COUNTA / COUNTBLANK (off by the number of error cells), a profile that counts error cells as valid, a grid and a CSV export that show the error text; sort and the number filters differ from the engine. Option A needs four slices (about 40 tests plus new ops, a format bump and menu items) for a layer the store does not have.

Decision (Team-Planner, overrides the default A of 13.5 for the reason above: new measured facts; reversible later by a hybrid): option B. A cell the engine cannot convert becomes NULL in the store table, exactly what the small-table app shows in its grid, model, measures and export. Error cells are never written by the store. What is lost (listed for the user): which cells failed and why, and an error count, until a later hybrid (NULL in the table plus a list of failed rows) is built if users need it; Remove errors / Keep errors on store tables are not available (they were not before).

B1 (one branch, two Haiku tasks like F2): (B1-1) production: `pq_plan._plan_convert_type` writes NULL for a cell that is neither null-class nor safe (`ELSE NULL`), the error-text expression and the error-cell-writable refusal (`CONVERT_ERROR_CELL_TEXT`, `facts.inexact`, odd column names) go away; the controller gate `_convert_clean_only_refusal` keeps `already_error`, `unusual` and `capped` and drops `fails`; the success status says that values that could not be converted are now empty when `facts.fails > 0`; store tests move from "error text" to NULL (an engine error cell maps to None in the compare); (B1-2) proof tools: in the convert sweep an engine error cell is compared as None against the store NULL; chains over columns holding such cells run against the engine run on the same table with error cells mapped to None (the NULL chains of G1a already prove every later step over NULL cells). Still refused: `already_error` (a source cell that already looks like our error text), `unusual` (cells the engine converts but the store does not convert exactly, e.g. 4-digit fractions, aware datetimes), `capped`.

Not part of B1, recorded: Power BI sorts NULLs FIRST in ascending order while the engine and the store put them LAST (descending equal): a measured difference of the engine sort, ledger item for a separate user-visible slice; Power BI raises on sort / dedupe / filters over error cells in the query layer, the engine and the store do not; date filters over a column with error cells equal the engine (Power BI not measured).

## 13.12 B1 merged (TASK 73 PASS, gate PASS) and what is left before the menu (2026-12-01)

Slice 3a option B is on main (commits 551f8ff B1-1, 4575e2a B1-2; one merge). A cell the engine cannot convert is a real SQL NULL in the store table; the store never writes error text. The controller gate keeps `already_error`, `unusual` and `capped` (now dead inside the job because the plan refuses the same three first); the success status says "values that could not be converted are now empty" when any cell failed (`facts.fails > 0`; not stored in the project). Team-Thinker TASK 73 PASS (high confidence): 140 real-controller converts (5 types x 2 seeds x 30 and 400 rows x 7 column names incl. quote, unicode, 150 characters, backslash) equal the two-stage engine cell by cell and the small-table twin (grid, profile counts, measures that run) in every case; 30,000 fuzzed cells, 7,500 neighbour-effect cells and 210 random 3-step chains with 0 differences; against Power BI's model only the engine's known value differences remain (`1,000`, `1,000.5`, `1,5`, `NaN`, `05/01/2026`), now shown as empty cells. The TASK 72 wrong answers (is_null family, COUNT / COUNTA / COUNTBLANK, profile validCount) are gone. Full gate PASS: 49,944 passed, 575 measures equal to Power BI, 831,798 answers replayed DIFF 0 CRASH 0.

Information lost, stated for the user: which cells failed, their rows and why, and the count, after the convert (recoverable only by Reload table). The status suffix is a stopgap; before a user-facing release the status should give the number of cells (not distinct texts) and survive a reopen.

Cleanup list (slice H1, small, one Haiku task): the suffix must not appear in the Undo status text (controller.py ~11789 stores `step_text` in the undo record); retire dead code (`CONVERT_DATE_TIME_PART_TEXT`, `CONVERT_ERROR_CELL_TEXT`, `convert_error_cell_writable`, `facts.inexact`, the dead gate branch or its sentence) after grep; restore the cell equality in `test_after_an_unconvertible_cell_a_clean_date_column_converts_without_the_suffix`; rename the stale-named tests; the equals / not_equals refusal keyed on the converted-column tracker as well as the model type (TASK 67 W1) with the edited-file test; TASK 67 W2 to W4 (tool hardening: non-canonical whole-number equals spellings and a boolean equals kind counted as known-refused with the plan-level difference asserted; a sweep that fails when a named refusal appears on an allowed clean step; relabel `convert_type:text` in the clean chains; two chained later steps).

Before the menu (2b-4), decisions and work: (1) re-typing a converted column after reopen (T66 dead end: undo after reopen says nothing to undo; a convert cannot be redone; only Reload table); (2) position constants and the notify property (13.2 item 8); (3) the grid shows an empty cell for NULL in the store and "(null)" in the small-table grid (decide which to keep); (4) CSV export writes datetime with `T` and boolean `TRUE` for store tables against a space and `True` for small tables; (5) datetime-typed store columns: every measure that reads one is refused ("large tables do not support datetime yet"); (6) decimal duplicate removal and value-comparing filters on converted columns are refused by name; (7) Power BI sorts NULLs first in ascending order, the engine and the store last (user-visible slice for the engine sort); (8) the Using-locale Change type (engine) still differs on blank/null/timestamp; (9) one-time notice for saved small-table projects whose Date column came from timestamp text; (10) culture (day/month, month names, thousands: Power BI 1,000 gives 1000, the engine and the store give an empty cell). Items 9 and 10 and the null-or-error-text decision need the user.

## 13.13 Team-Thinker TASK 74 outcome: menu readiness and the decided first menu (2026-12-01)

Measured on the real window (probes `/Users/armaan/pbi_scratch/d2_review/t74x/`): a user can ALREADY reach the store convert, but only to text: header menu item "Convert to text (permanent step)" (DataView.qml:1466-1475, `convertActiveStoreColumnType`). The five new types are reachable through nothing, but two controls already look live and refuse: the "Column type" combo + "Apply type" in DataView.qml:1109-1165 and the ribbon combo `columnToolsDataType` (ToolsRibbonControls.qml:303-331). Both call `setColumnType`, which refuses a store table with "Power Query transformations is not available for large-data tables yet..." (controller.py:6031-6033). Correction to 13.12: the store grid already shows "(null)" for NULL cells of converted columns, exactly like the small grid (table_model.py:1848); no decision needed there. Undo depth is one; after save and reopen Undo is gone while the types persist; "Convert to text" stays visible on a converted column and always answers "already converted"; re-typing is possible only through Reload table (two prompts, clears all steps). The success status uses internal ids ("whole_number") and the suffix has no count (`facts.fails` counts distinct texts).

Decision (Team-Planner; the user is away; reversible; every item below is code on main, not a release): build the smallest honest menu on the controls that already exist, not a new header submenu (a submenu moves the Undo position in seven test files). Slices, one Haiku task each, after H1 is merged (same file controller.py): M1 a notify Property that tells QML which columns of a store table are converted (new signal on convert, undo, reload, open, close; tests for each), hide "Convert to text" for converted columns, and route `setColumnType` on a store table to the store convert for the five new types (and text) so the existing combos work; time and any keep the named refusals; a converted column's combo and Apply are disabled with a tooltip that names Undo / Reload table; M2 wording: human type names in the success status and refusals ("Whole number", "Date/time", ...), the "already converted" refusal names Undo (this session) and Reload table, the Change-type refusal no longer says "Power Query"; M3 optional: a correct count of cells that could not be converted (separate count query) in the status; M4 Team-Thinker acceptance on the real window per type, reopen, undo, reload. Defaults for the open questions until the user answers: culture forms (`1,000`, `1,5`, `05/01/2026`, `NaN`) ship as empty cells with the suffix text unchanged and a line in HANDOFF (a locale choice is a later slice); NULL for unconvertible cells accepted; re-typing after reopen is Reload only; the existing combos work for the five types on store tables.

Known and listed, not blocking: datetime measures refused on store tables; decimal duplicate removal and value-comparing filters refused by name on converted columns; the permanent Sort puts NULL last in ascending order (Power BI first), the header-click view sort puts NULL first ascending; CSV export writes datetime with `T` and boolean `TRUE`; the silent change of saved small-table projects (one-time notice needs the user).

## 13.14 H1 merged (TASK 75 PASS, gate PASS) (2026-12-01)

H1 (commit 2a72ca9; merged with main 747d1c9) is on main: the undo status and menu label no longer carry the "values that could not be converted are now empty" suffix (success status only); the dead convert code is gone (`CONVERT_ERROR_CELL_TEXT`, `CONVERT_DATE_TIME_PART_TEXT`, `CONVERT_BLANK_OR_BAD_TEXT`, `CONVERT_ERROR_MAX_CELL`, `convert_error_cell_writable`, the controller's clean-only gate: the plan refuses already-error, run cap and unusual forms first and no refusal was lost, TASK 75); the value-comparing filter refusal on non-text columns is now also keyed on the converted-column tracker (TASK 67 W1; an edited saved file whose model type says text cannot run `equals` / `contains` on a converted column; `is_blank`, `is_null` and the number filters still run); stale tests fixed; proof tool hardened (spelled whole-number and boolean equals kinds counted as known-refused with the plan-level difference asserted, a named refusal on an allowed clean step fails the sweep, convert-to-text after a convert counted refused-by-tracker, two-step chains). `facts.inexact` stays as a field that is always 0. Full gate PASS: 49,962 passed, 575 measures equal to Power BI, 831,798 answers replayed DIFF 0 CRASH 0. Minor, open: two stale comments in pq_plan.py (~131) and pq_facts.py (the word "error cell" for `fails`); the tracker is replayed for every value step (not timed). Next: M1 (menu, Haiku, running), M2 wording, M3 optional count, M4 Thinker acceptance on the real window.

## 13.15 M1 and M2 merged: Change type on large tables is user-reachable (TASK 76 and 77 PASS, gate PASS) (2026-12-01)

On main (commits 53b3ea1 M1, 6b03c62 M2; one merge): on a large (store) table the existing "Column type" combo with "Apply type" (DataView.qml) and the ribbon combo (`columnToolsDataType`) now run the store convert for Text, Whole number, Decimal number, True/False, Date and Date/time (`setColumnType` calls `convertActiveStoreColumnType` when a store table is active); Time and Any keep a named refusal; a converted column's combo, Apply and "Convert to text" (header menu) are disabled / hidden, with the tooltip "This column was already converted. Undo the last step if it is still available, or use Reload table to start over (this clears all steps)."; the converted-column list reaches QML through the notify property `storeConvertedColumns` (never stored; 17 events with 0 stale lists, TASK 76); the success status reads "Changed the type of 'x' to Whole number; values that could not be converted are now empty; N rows left." (human names from one mapping `convert_type_label`, `pq_plan.py`); the selected column stays after Apply. Team-Thinker TASK 76 PASS (real window, five types, both combos, mutants) and TASK 77 PASS (81 distinct texts, no raw type id left; selection holds in both controls; tooltip true in the three states; small tables unchanged). Full gate PASS: 49,997 passed, 575 measures equal to Power BI, 831,798 answers replayed DIFF 0 CRASH 0.

What a user meets (decided defaults, not yet confirmed by the user): culture forms (`1,000`, `1,000.5`, `1,5`, `05/01/2026`, `NaN`) become empty cells with the generic suffix; unconvertible values become empty and only a count-less note says so; re-typing a converted column is Reload table only (clears all steps; undo depth one; no undo after reopen); datetime measures are refused ("large tables do not support datetime yet"); decimal duplicate removal and value-comparing filters on converted columns are refused by name; the permanent Sort puts NULL last in ascending order (Power BI first); CSV export writes datetime with `T` and boolean `TRUE`.

Left: M3 (a correct count of cells that could not be converted, separate count query; optional), M4 (Team-Thinker acceptance on the real window per type: reopen, undo, reload, big file), then the user decisions: culture, one-time notice on load for saved small-table projects, null-or-error text confirmation, OpenCode API key. Parked polish: the engine's sort puts NULL last in ascending order, the Using-locale Change type (small tables), the datetime gate (7 to 9 digit fractions, Z forms), the export spelling of datetime and boolean.

## 13.16 M4 acceptance (TASK 78) and P1 polish merged (TASK 79 PASS, gate PASS) (2026-12-01)

M4 (Team-Thinker TASK 78, real window, 300,000-row seeded CSV, large mode above 100,000 rows / 10 MiB / 500,000 cells): PASS at about 80%: five types equal the engine and the small-table twin (0 cell differences, equal NULL counts); each convert about 1 to 3 s; header label, status, measures (COUNT, COUNTA, COUNTBLANK, SUM, MIN, MAX, DISTINCTCOUNT where the store allows them), profile panel, visuals on a converted numeric column all correct; undo, re-apply, second convert, Reload table (two prompts), save / close / reopen (types, disabled combos, tooltip, grid, measures) correct; Cancel and Esc stop a running convert in about 0.02 s with nothing written; peak memory modest. Rough edges ranked in TASK 78: (1) a convert where nothing converts blanked the whole column silently; (2) culture forms (about 79,000 cells in the file: `1,000`, `1,5`, dd/mm/yyyy, AM/PM) emptied with a note that said "could not be converted"; (3) wrong filter-refusal wording for True/False; (4) permanent Sort puts NULL last, header-click sort NULL first (Power BI: NULL is the smallest: first ascending, last descending); (5) Reload prompt showed raw ids; (6) "store is busy" shown over a running convert; (7) export `T` / `TRUE`, pre-existing card and numeric page filter refusals.

P1 (commit c17b10b) fixes 1, 2 (honest count), 3, 5, 6: the success status reads "N of M values could not be converted and are now empty (forms that depend on a regional setting, such as 1,000 or 05/01/2026, are not converted yet)" with `N = facts.non_empty - facts.safe_ok` (no new query); a convert where every non-blank value would be emptied is refused before anything is written ("None of the N values in this column can be converted to <Type>."); the filter sentence reads "on a column that is not text"; the Reload diff uses the type labels; the profile refresh no longer overwrites the job's status. TASK 79 PASS (85%): the count equals the small-table twin's error count over 270+ type/value pairs and a real SQL count on 300,000 rows; refusals leave the table unchanged on every route; no test demoted. Full gate PASS: 50,011 passed, 575 measures equal to Power BI, 831,798 answers replayed DIFF 0 CRASH 0.

P2 (small, Haiku): singular wording ("None of the 1 values" -> "the only value"), the regional-setting hint in the all-fail refusal, the regional clause only for types where culture forms matter (not True/False), the same "on a column that is not text" sentence for Replace, Trim and Clean (controller.py ~10959 and five tests), status line elide. After P2: S1, the engine and store sort NULL order (user-visible change on small tables: NULL first ascending as Power BI; Team-Thinker measures the exact rule first), then the user decisions (culture; load notice; NULL-or-error text) and Antigravity/OpenCode when available.


## 13.17 P2 merged (TASK 81 PASS, gate PASS) and the sort-order measurements (TASK 80) (2026-12-01)

P2 (commit a9f7dd4, wording only, controller.py and Main.qml): singular "The only value in this column cannot be converted to <Type>", the regional hint in the all-fail refusal, the regional clause only for whole number, decimal number, date and date/time (not True/False, not text), the "column that is not text" sentence for Replace, Trim and Clean, and a tooltip with the full text when the status line is truncated. Gate: 50,024 passed, 2 skipped, 29 xfailed; 575 measures equal to Power BI; 831,798 saved answers DIFF 0 CRASH 0. Team-Thinker TASK 81 PASS with two low findings, both open and accepted: the tooltip's truncation condition has no hover test (mutant M4 survives; a QTest hover test works offscreen), and the hint always uses the same example pair "1,000 or 05/01/2026" (a per-type example is a later wording slice).

TASK 80 (Power BI, Table.Sort, about 90 expressions, nothing saved): NULL and blank cells sort FIRST ascending and LAST descending for text, whole, decimal, boolean, date, datetime and time. A CSV blank is empty text, which sorts like null (null before '' only matters for a column holding both). Text order is ordinal on UTF-16 code units; numbers by value; logical false before true; multi-key is a composite comparer. Ties are NOT stable for 17 or more rows (introsort; emulated exactly in Python by the Thinker, not ported: cannot be done in SQL). Error cells make Power BI fail the whole step (the engine puts them last). Differences that stay after S1: numeric-looking text columns (the engine sorts them numerically), astral characters (UTF-16 versus code point order), ties from 17 rows, error cells, null versus '' order, `any` mixed columns, and the pivot's own key order.

Decision (Team-Planner; reversible; user-visible on small tables): S1 changes only the empties rule: ascending puts empty cells first, in their original order; descending is unchanged. Engine and store plan must move together (engine alone breaks 54 tests; with the store plan 11 hand-written expectations remain). The pivot's final key sort keeps the old rule (its own slice). Slices: S1-1 engine, store plan, tests, a frozen Power BI battery for tables of 16 rows or fewer (brief S1_1); S1-2 the proof tool tools/pq_store_diff.py and its tests (brief S1_2). Effects: Sort Rows then Keep top rows returns the blank rows (as in Power BI); saved small-table projects re-run their steps on load and reorder; saved store sort steps are physical tables and stay as they were. The grid's header-click sort already puts NULL first ascending, so step and header click will agree.

## 13.18 S1 merged: Sort Rows puts empty cells first when ascending (TASK 82 and 83 PASS, gate PASS) (2026-12-01)

On main (commits 174e90d S1-1, edd1897 S1-2, 3d722eb S1-3; one merge): `_sort_rows` has the keyword `empties_first_ascending` (the two step call sites pass True; the pivot keeps the default), the store plan's `_sort_select` flips the empty flag by direction, and `tools/pq_store_diff.py` follows (its wrong variant is now `mutant_sort_nulls_last_asc`). Tests: `tests/pq_sort_answers.json` holds 28 Power BI answers for tables of 16 rows or fewer (23 equal, 5 known different: text_numlike ascending, text_allnumeric both ways, text_null_and_empty both ways); `tests/test_pq_sort_multi_key_power_bi.py` locks the four direction combinations through the engine, the M `Table.Sort` route and the store (stacked single sorts: the store has no multi-key step). Gate: 50,078 passed, 2 skipped, 29 xfailed; 575 measures equal to Power BI; 831,798 answers DIFF 0 CRASH 0. Thinker mutants: 24 of 25 killed, the one survivor is equivalent.

Still different from Power BI, listed and not claimed: null before empty text (both directions), a text column whose cells are all numeric-looking (the engine sorts it numerically), astral characters (UTF-16 versus code point order), ties from 17 rows (introsort), error cells (Power BI fails the step), `any` mixed columns, the pivot's own key order (Power BI: null and '' first, then ordinal). Effects to tell the user: saved small-table projects reorder on load; saved store sort steps are physical tables and keep the old order; Keep top rows after an ascending sort returns the blank rows (Power BI's tie order for its Top-N path differs again).

Next: the user decisions in 13.15/13.16 (defaults apply), the tooltip hover test and per-type hint example (low, from TASK 81), then the mainstream M library functions (Date/DateTime IsInNext/Previous N*, Table, Value, List), each with Power BI answers.

## 13.19 The pending M functions classified; refusal slice MA1-MA4 merged (TASK 84, 86, 88; gate PASS) (2026-12-01)

TASK 84 (Power BI, about 90 probes): of the 92 core M names that were unbound, 15 can be implemented with a deterministic answer (Xml.Tables and Xml.Document have real use; Diagnostics.Trace is a debug aid; Table.WithErrorContext, Function.InvokeWithErrorContext, Variable.Value, Variable.ValueOrDefault, Table.FilterWithDataTable, Type.ReplaceTableKeys and six Geography/Geometry well-known-text functions are exact but of no real use), 38 are refused on purpose (16 clock N-variants; 12 engine internals; 4 identity; 2 connection; 4 Table.Fuzzy* because Power BI's similarity score is not a known formula: best fit error 0.065), and 39 are out of scope (16 cube, 23 connector plumbing). The earlier figure of about 42 mainstream functions and 3 to 5 working days was wrong; the real list is about 4 slices of work that matter (Xml) plus a few cheap ones.

MA1-MA4 (commits 54a23ee, ec1d287, 0e1d935, bf59fd2): `analytics_studio/m_engine/refused_fns.py` (61 names in six categories with exact reason phrases) and 16 names added to `_CLOCK_NAMES`; the refusal functions are variadic (a call with 2 or more arguments used to give an arity error, and a custom column stored error cells or the `otherwise` value: Team-Thinker TASK 86 FAIL, fixed in MA3); `is_refused` and `m_intellisense.py` list refused names as unsupported and only if they exist in Power BI (44 clock names do not); the script step guard (`run_m_script`) also reads the gap counter after the lazily built rows (MA4). Tests: tests/test_m_refused_names.py, tests/test_m_intellisense_refused.py, the restored original custom-column formula. TASK 88 PASS with 15 mutants all killed.

Open finding (not new): in the script path an unbound library name (353 names including all connectors) hidden by try/otherwise stores the fallback, because "matches no exports" does not count as an engine gap; the custom-column path has a pre-check. Slice MA5. XML: X1 (decoding and strict parser) FAILED Team-Thinker's review (TASK 87: 64% match on 160 fresh probes; UTF-8 error handling per byte instead of per maximal prefix; accept/reject gaps; 1.4 GB on a 5 MB file); Planner decision: keep the expat plus lexical pass design, fix pass X1b with accept/reject first, exact decoding second, refuse the code pages that differ, error texts third; revisit a hand-written reader only if the match rate stays low.

## 13.20 MA5 merged (TASK 89 PASS, gate PASS) (2026-12-01)

MA5 (commit 598cccd; one line of effect in `analytics_studio/m_engine/evaluator.py` `Env.lookup`): looking up a name that is in `PBI_LIBRARY_NAMES` but not bound calls `note_engine_gap()` before the unchanged "matches no exports" error, so the guards of the script step and the custom column refuse a script whose value depends on it. Before, `each try Salesforce.Data([Name]) otherwise 0` stored 0 in every row. Typos and real errors still store the fallback (Power BI gives errors there too). Measured by Team-Thinker: a user `let Salesforce.Data = (x) => 1` stores 1 in both Power BI and the engine. Gate: 50,806 passed, 2 skipped, 29 xfailed; 575 measures equal; 831,798 answers DIFF 0 CRASH 0. Open (low): shadowing test, eager-guard test, `#shared` lacks unbound library names (`Record.HasFields(#shared, "Salesforce.Data")` is false, Power BI true), refusal text names no function.

## 13.21 Xml.Tables merged (TASK 87-94; gate PASS) (2026-12-01)

Commits X1 0c35fb0, X1b ab7e283, X1c 8b12973, X2 fc534b9, XM1 2d00dc9, X2b 9ff4015, X2c e61795b (one merge). `analytics_studio/m_engine/xml_fns.py` (decode_xml_input: Text and Binary; BOM wins; .NET UTF-8 replacement rule; UTF-16/32 rules; code pages with Power BI's undefined-byte mapping; refused pages 38598, 65000, 932, 936, 949, 950, 20932, 50220, 51932 by name; parse_xml: expat plus a lexical pass, namespaces in our code, entity limit 1,024, DTD subset incl. parameter entities, NOTATION/NDATA, ATTLIST defaults, xml:space check, lazy line/position) and `xml_tables.py` (Xml.Tables shape rules T0-T12, Namespace: prefix for URIs without a colon, attribute pseudo-column order, xmlns on self-closing elements, text-only root test, xml:space preserve). Frozen Power BI answers: tests/pq_xml_input_answers.json (1,093 rows), pq_xml_tables_answers.json (498), _2 (279), _3 (204).

Decisions: keep the expat plus lexical-pass design (Team-Thinker recommended a hand-written reader after TASK 87 at 64% and TASK 90 at 78% on fresh inputs; after fixes TASK 92 measured 99.2% outcome and 0 crashes, so the hand-written reader was not needed); outcome (accept/reject, decoded value, shape) must be exact, error wording is secondary. Every fix pass was followed by a Team-Thinker round on brand-new inputs because the coders fit to the probes they see (X1b 100% fitted vs 78% fresh; X2 498/498 fitted vs 81.7% fresh; after X2c 100% on 180 fresh). Power BI session cache: a literal text starting with U+FEFF is an error for Xml.Tables and Xml.Document (fresh); "accepted" answers came from a session cache after the same document had run in a binary form: measure zero-width characters fresh per document.

Open: Xml.Document (answers saved: d2_review/x5x/c3_out.json, c4_out.json; takes (contents, encoding) only; BOM rule as Tables); restore 12 rows wrongly excluded as cache confound (x4x_b2_36, b4_53..63); wording of U+FEFF in a name; depth about 4,000 nested elements refused cleanly where Power BI answers to 8,000; memory about 4.6 KB per row (1.3 million rows 5.9 GB); `{[Name="i"]}` table item access and Table.ExpandTableColumn on nested columns are M evaluator gaps (refused cleanly; highest user impact after Xml.Tables); text positions of some malformed-XML messages; refused code pages.

## 13.22 Xml.Document, table item by record, Table.ExpandTableColumn merged (TASK 95-99; gate PASS) (2026-12-01)

Commits X3 9338da9, T1 fecdc7d, T2 9672f31, MF1 c5a232c, MF2 e55479b (one merge). `xml_document.py` (D1-D8 plus four fix rules: namespace declarations added on inner-XML elements in reverse first-use order after the attributes; attribute escapes for newline, carriage return and `>` in inner XML; first-CDATA rule; xml:space preserve for whitespace-only text), `table_fns.table_item` for record indexes (field values forced first; fields compared left to right per row with early exit; scan stops at the second match; zero-match and several-match errors; `?` returns null only for zero matches; numeric index texts; error order on non-table receivers), `_expand_table_column` (missing columns null, null cell one row of nulls, kind any, Power BI error texts for conflicts and argument types; non-table cells note an engine gap so try/otherwise cannot store a fallback).

Measured by Team-Thinker on brand-new inputs (rule: at least 97% exact, refusals reported separately, 0 crashes): Xml.Document 186/200 then 200/200 after the four rules; table item 275/294 then 290/294, then 241/250 (99.2% excluding 7 clean TransformColumnTypes refusals); Table.ExpandTableColumn 154/168 (94.5%), then the non-table-cell gap note and listed known differences (43 of 218 saved rows: 32 lazy-or-list-cell, 5 nestedjoin-null-kind, 5 outside-refusal, 1 sort-tie-after-expand; none hides a value difference; all 32 lazy rows are refused in script steps and custom columns).

Open (known limits): typed nested columns (kind any instead of the declared kind); lazy per-row errors (the engine raises eagerly); list cells (Power BI expands them like tables); NestedJoin kind null for absent columns; three-field keys with several error cells (e024, e037); `#table` literal with an `error` cell hidden by try/otherwise (table_fns.py `_table_literal` forces cells: note_engine_gap there, one line); Table.TransformColumnTypes with `type any` or `nullable number` refused; table item lookup per row is O(n squared) at 5000+ rows; Table.Distinct on nested values and the row projection `Table.Schema(t)[[Name],[Kind]]` refused; Table.Pivot after expansion refused; NestedJoin kinds other than LeftOuter refused.

## 13.23 MA6 merged; SF1 and SF3 fresh-round failures (TASK 101-103) (2026-12-01)

MA6 (965c23a) merged after TASK 101 PASS: 11 probes and 80 fresh expressions give 0 stored-but-different results (old code: 36). Open: `#shared` leaks through Record.FieldNames, FieldCount, FieldValues, ToTable, Combine, TransformFields, AddField, RenameFields, ReorderFields (cheapest fix: note a gap whenever `#shared` is used as a value other than the direct first argument of HasFields, Field, FieldOrDefault or a field access); tests to add: direct literal error text, count 1 with a named gap in a literal, a 2-thread test.

SF1 (Trace, TraceLevel, InvokeWithErrorContext, WithErrorContext, Variable.Value/ValueOrDefault, FilterWithDataTable): 558/628 = 88.9% on fresh inputs. Causes: the Trace record message form (fields Name and Data only), argument order (all arguments forced first, then types, then checks), error codes. Brief SF1b. SF3 (Geography/Geometry WKT): 1,063/1,116 = 95.25%. Causes: number grammar with a dot, G15 rounding half away from zero, whitespace and tagged-text token rules, 28-level nesting limit, writer rules (kind upper-casing, empty structures, FULLGLOBE, SRID conflict). The SRID 2147483647 quirk was a stale probe file, not Power BI behaviour. Brief SF3b. Both stay off main until a fresh Thinker round reaches 97%.

## 13.24 SF1 and SF3 merged (TASK 102-107; gate PASS) (2026-12-01)

Commits SF1 edaf025, SF1b 030fa83, SF1c 8ff715a, SF3 187b54d, SF3b 9dd0c4e, test list fix 3ee9bf3 (one merge). Fresh-probe results: SF1b 952/1,026 (92.8%; 98.6% on rows SF1 owns); SF1c 317/318 on rows the engine owns (99.7%), 0 regressions against main on 125 wide arity probes; SF3b 1,661/1,679 (98.9%), 0 crashes on 400k fuzz inputs. Evaluator change (evaluator.py `arity_error`): all passed arguments are forced in order, then the arity error carries Detail [Pattern, Arguments], Message.Format/Parameters and ErrorCode 10065/10067; applies to all non-variadic functions including user closures. Known differences (51 rows SF1, a few SF3): list literal items built eagerly, #table error cells, Number.FromText error fields, Value.Metadata of error records, number-literal rounding near double midpoints (old .NET parser; general, not spatial).

Found while measuring: 44 library functions have wrong minimum/maximum argument counts in the engine (fix SIG1 f12e483 awaiting review); MA7b closes the #shared leaks (whole-value uses refuse; f03c770, review needs Power BI open); SF3c (754e716) adds the Power BI upper-case table and four writer rules. SF2 (Type.ReplaceTableKeys) not built.

## 13.25 SIG1 merged; storage cleanup; MA7c, MA7d (TASK 111; gate PASS) (2026-12-02)

SIG1 f12e483 merged (merge commit df8ac8a): 44 library functions now refuse optional parameters and argument counts the engine does not implement; the table comes from Team-Thinker's live audit (TASK 107, `sig_res.json`). Gate: 61,382 tests passed, 575 measures equal to Power BI, 831,798 saved answers DIFF 0. Known gap kept: List.LastN error record.

Team-Thinker TASK 111 (no Power BI needed): REA can settle declared argument counts, name rules and the .NET spatial calls, but only a live Power BI answer settles lazy versus eager forcing, error-record fields and the fresh 250/300-row rounds. Order: MA7c tests, SIG1 merge, `#shared` fix, SF3c live round then merge, SIG1 and MA7b fresh rounds, List.LastN, SF2 last. SF3c and MA7b stay off main until a live round.

MA7c 180cbba (branch ma7-shared-leaks, tests only): kills mutant M4 (argument-index rule); M2 (shadow check removed) gives the same refusal on every probe tried and differs only in the gap count, so it is recorded as equivalent in outcome. MA7d (brief MA7d): `#"#shared"` and a user binding named `#shared` refuse until measured.

Storage: pbi_scratch cut from 217.6 GB to 3.6 GB (359 folders deleted after a scan of 1.05M files against git; 27,377 unique small files archived in /Users/armaan/pbi_archive, 422 MB). gridcraft/target (11 GB, ignored build output) deleted; the project folder is 1.4 GB.

## 13.26 MA7b, MA7c, MA7d merged (TASK 113; gate PASS) (2026-12-02)

Commits MA7b f03c770, MA7c 180cbba, MA7d 263130c (merge 7711e1b). Gate: 61,755 tests passed, 575 measures equal to Power BI, 831,798 saved answers DIFF 0. Whole-value uses of `#shared` refuse; the quoted name `#"#shared"` and a let or parameter binding named `#shared` refuse (Power BI answer not measured). Team-Thinker TASK 113 (393 probes, no Power BI): 327 refused, 66 stored, 0 crashes, 0 bypass; about 3% of the 66 stored rows may differ in Power BI (guess). The 66 rows with the engine value are in docs/pending/ma7_stored_unmeasured.json for the live round. Mutant M2 (shadow check) is equivalent in outcome (same refusals, different gap count).

Static evidence (TASK 112, installed Power BI files read with IL tools, no Power BI running): `#shared` is its own node, `#"#shared"` an ordinary unbound name, `let #shared = 1` "Invalid identifier."; Type.ReplaceTableKeys/AddTableKey/TableKeys shapes and two error texts; List.LastN argument errors; 11 more SIG1 rows confirmed. SF2 (sf2-table-keys 390bef7, TASK 114 verdict MERGE NOW) and SF3c (754e716) are still off main.

Found, not yet fixed (pre-existing; need a live answer first): type equality `type table [ID=number] = type table [ID=number]` and `Type.Is(t,t)` store false (Power BI very likely true); `Table.TransformColumnTypes` on a keyed table's key column drops the key; `Table.FromColumns` with a table type stores a conversion error.

## 13.27 SF2 merged (TASK 112, 114, 115; gate PASS) (2026-12-02)

SF2 f1bb538 + SF2b 390bef7 (merge 42b164a): Type.ReplaceTableKeys added; Type.AddTableKey keeps the key; Type.TableKeys returns records [Columns, Primary]; the unknown-column and second-primary errors carry Power BI's text and Message.Format/Parameters (ErrorCode unmeasured, null); every case TASK 112 marked unchecked refuses, as do keyed table types applied to a table value and ReplaceFacets of a keyed type. Gate: 61,792 tests passed, 575 measures equal to Power BI, 831,798 saved answers DIFF 0. Team-Thinker TASK 114: 462 probes, 0 crashes, verdict MERGE NOW. Probe sets (277 + 185) are in /Users/armaan/pbi_scratch/d2_review/m_t114x and still unmeasured.

TASK 115 (static IL): type equality in Power BI is reference identity, so `type table [a=number] = type table [a=number]` is false (the engine already matches; the earlier "very likely true" claim was withdrawn). Found wrong stored values still open: Table.RemoveRowsWithErrors drops keys (Power BI keeps, high confidence); Table.TransformColumnTypes of a key column drops the key (Power BI probably keeps, 75% guess); Table.FromColumns with a table type stores a conversion error (Power BI accepts). Brief KEYS1 covers all three.

## 13.28 KEYS1 merged (TASK 115, 116; gate PASS) (2026-12-02)

KEYS1 6d06241 + KEYS1b 346a4d5 (merge 470b78f). Table.RemoveRowsWithErrors keeps the source keys, marked unmeasured, so Table.Keys and Value.Type of a keyed result refuse. Table.FromColumns accepts a table type (names and column types as given), a number (Column1..N) and null; every uncertain case refuses (count mismatch, empty lists with columns, bad columns arguments including text, ragged lists, keyed table types). Gate: 61,819 tests passed, 575 measures equal to Power BI, 831,798 saved answers DIFF 0. Lesson recorded: a first draft made Table.TransformColumnTypes refuse on a retyped key column from a static IL guess (75%); five saved Power BI answers (tests/test_m_engine_keys_223.py, test_m_engine_gaps_227.py) show Power BI drops the key, so the engine was right and the draft was removed. Static IL evidence (TASK 112, 115) is a hint, never a replacement for a saved or live Power BI answer.

Open for the next live Power BI round: SF3c (754e716); the 66 stored MA7b rows (docs/pending/ma7_stored_unmeasured.json); SF2 error codes and the unchecked key cases (briefs/SF2_evidence.md); Table.FromColumns argument order of the count error and the empty-lists error; type equality rows (expect false); the SIG1 fresh round (TASK 110).

## 13.29 HYG2 merged (hygiene items 1, 2, 3, 6, 7 and the racy spill test; gate PASS) (2026-12-02)

HYG2 a5b69d7 (merge into main). Steadier tests: static visual lifecycle re-finds its QML items; the remove-column menu test reports leftover modal windows; the stale-modal test makes its window application-modal; CSV import tests no longer assert wall-clock time (counts and spies instead); `test_spill_dir_removed_when_open_fails` checks its own spill folder; undo refusal wording in controller.py ("undo is only available before the next save") with its three tests. Existing-test edits were limited to the files the hygiene items name (user approval 2026-12-02); saved Power BI answer files untouched. Gate: PASS (575 measures equal, 831,798 saved answers DIFF 0). One test the coder rewrote, `tests/test_csv_store_import.py::test_gap_interrupt_stops_a_long_duckdb_scan`, failed once beside other tests and passed alone (it still fires its cancel from a 0.3 s timer, so under load the cancel can arrive before DuckDB starts); fix pending as HYG3.

## 13.30 HYG3 merged (gate PASS) (2026-12-02)

HYG3 622598d: `test_gap_interrupt_stops_a_long_duckdb_scan` now fires its cancel from inside the first width pre-pass query (no timer): 20 of 20 passes idle, 20 of 20 with six CPU burners, mutant (interrupt removed) fails. Production code unchanged. Gate: PASS (575 measures equal, 831,798 saved answers DIFF 0). In this gate a different test failed once beside other tests and passed alone: `tests/test_store_pq_plan_writer.py::test_cancel_mid_flight_interrupts_and_store_stays_usable` (cancel timing under load; same kind of fix as HYG3). Known flaky list now: test_widening_the_window_restores_the_full_groups, test_interactive_filter_slots_async, test_ux184_data_pane_tree, test_route_requests cancel test, test_cancel_mid_flight_interrupts_and_store_stays_usable.

## 13.31 First live Power BI round of 2026-12-02 (TASK 117); SF3c merged (gate PASS) (2026-12-02)

Power BI Desktop was opened on the guest; Team-Thinker measured six rounds live (answers in /Users/armaan/pbi_scratch/d2_review/m_t117x/*_answers.json).
- A SIG1 (519 probes, main 2757316): equal 427, refused 85, different 7, dangerous 0, 98.4% exact on non-refused rows: PASS. Differences: List.LastN arity text ("between 1 and 2") and the `List.LastN({1,2,3})` error "We expected a CountOrCondition value."; `JoinAlgorithm.Dynamic` is missing from the engine.
- B MA7b/c/d (473 probes + 29 Expression.Evaluate): 62 of the 66 pending stored rows equal Power BI, 2 refused, 2 differ; `#"#shared"` is an ordinary unbound name ("The import #shared matches no exports..."), `let #shared = 1 in #shared` is a syntax error ("Token Identifier expected."). Dangerous: `Expression.Evaluate(text)` and `Expression.Evaluate(text, [])` have NO library names in Power BI and `#shared` inside the text is the environment record (engine stored library values): fix EVAL1 f80f345 (branch eval1-environment, 30 tests, mutants killed).
- C SF3c (432 fresh probes): 431 exact (99.8%, rule 97%): PASS; main without SF3c: 386 equal, 46 different, 11 dangerous (lazy empty structures). SF3c 754e716 merged (merge 9d3e524), gate 63,533 tests, 575 measures equal, 831,798 saved answers DIFF 0. Follow-up SF3d: MULTIPOINT/MULTILINESTRING/MULTIPOLYGON must check member kinds (a FULLGLOBE or wrong member) before collecting SRIDs.
- D SF2 (456 probes): equal 207, refused 224, different 25, dangerous 9 distinct rows: nullable table type becomes non-nullable after Add/ReplaceTableKeys; key error Message.Format has `#{0}` and ErrorCode 10224, primary-key error Detail lists all key records; ReplaceTableKeys raises the primary-key error before later columns are looked up; Table.FromRecords accepts a keyed table type. Brief SF2c.
- E (FromColumns, keys, type equality) and F (List.LastN) still running.

## 13.32 EVAL1 merged; round E result (gate PASS) (2026-12-02)

EVAL1 f80f345 (merge e6b731d): `Expression.Evaluate(text)` and `(text, record)` see only the environment record's fields (no library names); `#shared` inside the text is the environment record; an unbound name raises Power BI's `[line,startcol-line,endcol] The name 'X' doesn't exist in the current context.`; multi-line text with a missing name refuses. Gate: 63,563 tests passed, 575 measures equal to Power BI, 831,798 saved answers DIFF 0. Unmeasured: typo names get the same message (matches Power BI's rule for any unbound name, not separately measured), `@x` position.

Round E (live, 476 probes, KEYS1b on main): same 207, refused 257, different 12, dangerous 3 distinct. Power BI answers (all with table type [a=number,b=text]): the Table.FromColumns count-mismatch message is "The count of 'columns' (1) doesn't match that of 'columnNames' (2)." with {0} the number of LISTS and {1} the number of table-type fields; ragged lists are accepted with a type and the row count is the longest list; columns are lazy (error items in a list only fail on cell access; a non-list column only fails RowCount). Type identity: `Value.Type([a=1]) = Value.Type([a=1])` is FALSE; `let t = type table [a=number] in Type.TableRow(t) = Type.TableRow(t)` is TRUE. Follow-up brief LIVE2 (FromColumns lazy columns and counts, record-type identity, TableRow identity, List.LastN, JoinAlgorithm.Dynamic) after round F.

## 13.33 Rounds F, H done; LIVE2a merged (gate PASS) (2026-12-02)

TASK 117 finished all rounds. F (247 probes, List.LastN): same 162, refused 46, different 39, 24 dangerous (error fields). LIVE2a b815706 (merge a81c2c7): List.LastN and Table.LastN arity "between 1 and 2", out-of-range (10088), CountOrCondition (10013, Detail = list) and 64-bit errors as measured; JoinAlgorithm.Dynamic added to Table.Join; 241 saved answers (tests/pq_lastn_answers.json). Gate: 63,821 tests passed, 575 measures equal to Power BI, 831,798 saved answers DIFF 0. Open gap (strict xfail): `try List.LastN({1,error "x",3},1)` is {3} in Power BI; list literals build items eagerly in the engine (LAZY1, needs analysis first). A brief sentence that contradicted a saved answer (omitted count) was caught by the coder and removed.

## 13.34 SF2c merged (gate PASS) (2026-12-02)

SF2c 1130c48 (merge 29bc8ee): table-key functions match live Power BI round D (306 rows equal, 150 refused, 0 different of 456): Add/ReplaceTableKeys on a nullable table type give a non-nullable type; unknown-column Message.Format "The column '#{0}' of the table wasn't found.", ErrorCode 10224; second-primary-key error Detail lists all key records (ReplaceTableKeys), ErrorCode 10195; per-key conversion order; duplicates, empty and shared columns accepted; 448 saved answers (tests/pq_type_keys_answers.json). 16 older engine-behaviour tests that locked the pre-measurement guesses were updated (user approval). Gate: 64,272 tests passed, 575 measures equal to Power BI, 831,798 saved answers DIFF 0; one known flaky test (test_kpi_visual_lifecycle) passed alone. Unmeasured and marked: AddTableKey primary-key Detail/ErrorCode (null), ReplaceTableKeys with text Columns TableKeys output, Table.FromRecords with any table type (refused).

## 13.35 LIVE2b merged (gate PASS); priority change to real queries in the app (2026-12-02)

LIVE2b a7fef5e and follow-up 2e77fb5 (merge 7fc994b): Table.FromColumns and record/function type identity match live Power BI rounds E and H (326 of 486 equal, 160 refused, 0 different). Three spatial type rows left the known-different list because their answers now match; the engine still reports a plain record type for spatial records. First gate failed on that stale list (the brief's test filter left out spatial); second gate PASS: 64,765 passed, 831,798 saved answers DIFF 0.

User decision: make real Power BI queries run in the app. Probe of 56 typical steps (written from memory, source step replaced by `#"Sales"`): app 35, M engine 52; the 52 engine results equal live Power BI (TASK 119). File-source lines are refused. TASK 119 order: (0) refuse names the engine cannot see (live wrong-value bug), (1) list-literal gap note (TASK 118), (2) engine fallback for binding-stage translator refusals (Option A), (3) the remaining post-validation cases for declared types.

## 13.36 QREF1, LAZY1a, SF3d merged (gate PASS) (2026-12-03)

QREF1: a script step or M formula that reads a name the engine cannot see (another query, a parameter, a misspelling) is refused. Before, such a name inside try stored the fallback (reproduced: a filter removed every row). LAZY1a: a list-literal item that raises is an engine gap, so try cannot store a fallback (TASK 118: 20 dangerous probe rows; 297 saved answers). SF3d: MULTI* spatial writers check member kinds before SRIDs (432 live answers). First gate failed on three QREF1 tests the brief's filter missed; M briefs now run all M tests or the whole suite. Gate PASS: 65,511 passed, 831,798 saved answers DIFF 0.

Open: Change Type stores values that differ from Power BI (TASK 120; LOC1 running). 7 LAZY1a rows (recursion, List.Generate, List.Transform laziness) differ.

## 13.37 LOC1a merged (gate PASS) (2026-12-03)

TASK 120 found the shipped Change Type with Locale step storing values that differ from Power BI (1/1/50 as 2050, wrong-culture dates accepted, fr-FR 1.5 stored). LOC1a 330e461 (merge cd78d33): on 908 saved answers DIFF_value 15 to 0, error-cell-where-Power-BI-has-a-value 198 to 0, value-where-Power-BI-errors 59 to 0; unmeasured shapes refuse the step. A refused step makes its table fail to load on project open (before: loaded, possibly wrong). The first attempt also changed plain Change Type and broke 224 store-equivalence tests; plain Change Type is unchanged and open (LOC1b, needs the store SQL too). The proof tool no longer mirrors the locale step (11 baseline entries). Gate PASS 65,539, saved answers DIFF 0.

Open: LOC1b (plain Change Type: Z times, grouped numbers, two-digit years); unmeasured shapes such as a trailing currency symbol; the refusal message does not name column or row; one-time notice for projects whose values change (approved, not built).

## 13.38 ENG1 and S0/S0b merged (gate PASS) (2026-12-03)

ENG1 5481bea: `Table.PromoteHeaders` options `PromoteAllScalars` and `Culture`; 323 live answers: 307 equal, 8 refused, 8 known gaps (strict xfail), 0 wrong.

S0 132294b, S0b df710e2: a script step took column types from a run with no rows and converted the data to them. A script with a data-dependent type stored integer 7 where Power BI gives text "07". Now refused, also when an earlier step leaves the column names unknown.

Cost of S0: some scripts that loaded before (including ones using `Table.Transpose` or `Table.FromRecords`) are refused, although the review found Power BI loads them. Proper fix later: type the step from the data run. A saved project with such a script opens with that table absent and a message; the script is kept.

Gate: 65,863 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Next: Option B, full Applied Steps for scripts (`docs/superpowers/specs/2026-12-03-applied-steps-for-scripts-design.md`). Review finding: real Power BI queries start with a file, Enter Data or another query, and all four starts tried are refused at the first line.

## 13.39 B1a merged (gate PASS) (2026-12-03)

`analytics_studio/m_script_view.py`: step names, preview of any one binding, and a binding's text. Display only; the editor does not use it yet. A bad name in a later binding no longer blocks earlier previews.

Gate: 65,892 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Decision: one Applied Steps list, as Power BI has, not a second list. B1b-1 separates list row from step index with tests first; B1b-2 adds the binding rows and locks step actions on them.

Open: a script that doubles a list, text or table in a loop can use many gigabytes in preview or load (engine-wide, from review; needs a size cap). Open before B1b-2: which row stands for the script step when `in` is not the last binding.

## 13.40 B1b-1 merged (review PASS, gate PASS) (2026-12-03)

The Power Query editor no longer assumes that a list row is a step. No visible change. A differential run of 1,600 random action snapshots gave identical results before and after. Weak spot: 16 single-site mutants are caught by no test in `tests/test_ux_step_rows.py`.

Gate: 65,970 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

For B1b-2: Power BI shows one step per binding only when `in` is the bare name of the last binding; otherwise one step for the whole query (static read of its code and a 2021 Microsoft staff answer; the editor window was not looked at). Script rows get no delete, rename, move or gear yet; "Delete Until End" is the removal path.

Existing defects: the Advanced Editor is read only for a script step; the gear on a script step opens a blank window (fixed in B1b-2).

## 13.41 B1b-2 merged (review PASS, gate PASS) (2026-12-03)

One Applied Steps list shows every binding of a script when `in` is the last binding. View only: preview, column names and quality, formula bar read only. Removal path: "Delete Until End" on the second row. The first review failed (the editor stayed disabled after one click on a script row; no column names); fixed in a02288d.

Gate: 66,011 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Open: type icons on script step rows show text for every column; Insert Step After can reuse a script step's name pattern; the Advanced Editor is read only for every script step; the formula bar of an ordinary step after a script shows an internal message.

## 13.42 B1c merged (review PASS, gate PASS) (2026-12-03)

Script step rows show column type icons; ordinary step names cannot repeat a script step name.

Gate: 66,014 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Next: B2a, editable Advanced Editor when the query is exactly one script step. Measured cause of the read-only editor: the compatibility check runs under a probe query name. Queries mixing script and ordinary steps stay read only: ordinary steps before a script render wrongly, and steps after it are absorbed on Done.

## 13.43 B2a merged (review PASS, gate PASS) (2026-12-03)

A query that is exactly one script step is editable in both Advanced Editors. Mixed queries stay read only. On an ordinary query an unchanged Done now commits nothing (the main window no longer re-reads the source on such a Done; use Refresh).

Gate: 66,047 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Open: replacing or renumbering a step by hand in the text can move a description to a neighbouring step. Next after that: the first line of a query (Enter Data, then Excel and CSV files).

## 13.44 B2c merged (review PASS, gate PASS) (2026-12-03)

A step name or description is carried to another step only when the match is the only possible one; otherwise it is dropped. Gate: 66,061 passed (`tests/test_route_requests.py::test_cancel_all_with_one_running_and_three_queued` failed beside others and passed alone), 575 measures equal, 831,798 saved answers DIFF 0.

Found: Excel import drops the time of day from date-and-time cells (brief XL1; Power BI values not yet measured). A parser-only fix would blank saved columns that have a Changed Type to date, so that conversion must be added in the same change. Next stage design: run real query first lines on the M engine (brief S1).

## 13.45 S1 merged (review PASS, gate PASS) (2026-12-03)

New source kind `m_query` (project format 93 to 94): the whole table comes from the script, with column types from the engine, never guessed. No file, folder, network or database access from a script (review found none). No dialog yet; both script editors refuse this kind. Older copies of the app cannot open a format 94 project.

Gate: 66,088 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Open: no time or memory limit on a script (LIM1, before the paste screen); the app's sort treats numeric-looking text as numbers (existing; Power BI behaviour not checked); columns `a` and `A` are both accepted.

User decision 2026-12-03: load the first line before more step features. Editing the script of an existing query moves after Excel loading.

## 13.46 LIM1 merged (review PASS, gate PASS) (2026-12-03)

M evaluation has a budget (steps 60M + 200 per input row; items 12M + 20 per input cell; characters 100M + 500 per row + 8 x input; clock 60 s). A limit hit cannot be caught by `try` and refuses; the project still opens.

Gate: 66,156 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Known limits: a per-row `Table.SelectRows` over 2,000 rows is refused (38 s without the budget); a record-heavy runaway may reach about 2 to 3 GB (estimate, not run); one long library call is not interrupted and the app is blocked while it runs; a time-limit refusal depends on the machine; custom column about 7% slower. Lesson: a review probe reached 23 GB on the shared Mac; every size probe now uses small patched limits.

## 13.47 S2a merged (review PASS, gate PASS) (2026-12-03)

Get Data > Blank Query creates an `m_query` table from a pasted script. Review used the exact Enter Data shape and every common type in the real app.

Gate: 66,166 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Follow-ups: the query runs three times on Done and the preview runs on the screen thread; the editor opens with an error before typing; refusal messages show Python type names; editing the script of a created query is not built (S2b).

## 13.48 S2c merged (review PASS, gate PASS) (2026-12-03)

Blank Query evaluates once for paste and Done, shows no error before typing, and gives plain refusal messages.

Gate: 66,171 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Next: CSV1. By rule it refuses any file with a double quote or a byte-order mark and dates not written yyyy-mm-dd; the real-file share refused is unknown (no sample). Found: `Csv.Document` is not charged to the budget (fixed in CSV1); text conversion assumes en-US everywhere (Power BI behaviour under other locales not checked).

## 13.49 CSV1 merged (review PASS, gate PASS) (2026-12-03)

A pasted query may read a CSV file: `Csv.Document(File.Contents("path"), [..])`. The path is only a key; the file is the one the user picks with Choose file. Project format 95. The first review failed (old preview rows stayed after a refused file change, so Done could save them); fixed and re-reviewed. Its Duplicate finding was withdrawn.

Gate: 66,201 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Follow-ups: the label says "one chosen CSV file" although several files and .txt/.tsv work; a pick made during the 600 ms debounce after a path change is dropped; picking an unreadable file keeps the earlier preview and Done enabled (saved data still matches the shown rows); a hand-edited project can make open read any .csv/.txt/.tsv path (ask before reading outside the project folder). CSV quoting, byte-order marks and locale behaviour are not measured against Power BI.

## 13.50 S2b-1 merged (review PASS, gate PASS) (2026-12-03)

Session plumbing for a changed script query; no new screen yet. A script query is now evaluated only on open or Refresh; the Power Query window, type changes and calculated columns use the loaded rows. This fixes: with a query using `Number.Random()`, renaming another query failed at Apply and lost the session. The first review failed (a calculated column reread the file but the cache kept the old rows); fixed and re-reviewed.

Gate: 66,215 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Follow-ups: the Power Query window gives no sign that a file query's rows may be older than the file; a query that failed at open can evaluate when the editor opens while the main table still says failed; changing both parents of an append in one session would be refused at commit (S2b-2 refuses it earlier).

## 13.51 S2b-2 merged (review PASS, gate PASS) (2026-12-03)

The Advanced Editor opens and edits an existing script query. Done refuses, with the session intact: a removed, renamed or retyped column (here or in a dependent), a new column that collides with a calculated column or measure name, a broken button step, a relationship key that stops being unique, and a second script edit that feeds the same append or merge before the first is applied. Two reviews failed first (session lost at Apply; then the other append parent was re-read and saved unasked).

Gate: 66,247 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Follow-ups (reviewer reports, not reproduced by the Planner): on main before this slice, an append or merge over a query with a calculated column fails at Refresh All or at Apply after Refresh preview; changing a parameter used by a referenced query loses the session at Apply; saved dependents show stale previews after a step edit; the relationship check at Done ignores a staged step on a dependent; a query that failed to load cannot be repointed to another file.

## 13.52 PARAM1 merged (review PASS, gate PASS) (2026-12-03)

Changing a parameter under a query with reference, append or merge dependents applied with "source changed" and lost the session. Fixed; the first fix could store stale dependent rows and was failed in review.

Gate: 66,257 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Still refused with session loss, as before (reviewer report): change a parameter, change it back, then add a step on the parent; only the dependent reads the parameter and a step is added on the parent; a parameter read inside a custom function.

## 13.53 FB1 merged (review PASS, gate PASS) (2026-12-03)

Live bug fixed: a script step added after a number, logical or date equals filter ran the app's generated M, which compares with text, and returned the wrong rows (reproduced 3 rows to 0). A script step is now allowed only when the query has no applied steps. For such queries the editor now also hands refused forms of known functions to the engine.

Gate: 66,280 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Coder count, not re-run by the Planner: 53 of 56 typical steps accepted in the Advanced Editor on a query with no steps (was 35).

Follow-ups: volatile functions inside a fallback script are accepted then fail at commit (FB3); the engine's own reason is hidden when it refuses; the generated M for equals/not-equals is wrong on its own and ordinary steps differ from the engine on several conversions (FB2); test_kpi_visual_lifecycle failed twice in parallel runs outside the gate.

## 13.54 FB3 merged (review PASS, gate PASS) (2026-12-03)

The engine counts random draws; the Advanced Editor refuses a step when the count moves, keeping the typed text. Before, such a script was lost at commit or, with few possible results, stored. A first fix that ran the script twice was replaced after review.

Gate: 66,293 passed, 3 skipped, 46 xfailed, 1 failed only beside other tests and passed alone (test_route_requests::test_cancel_all_with_one_running_and_three_queued); real app 575 measures equal; 831,798 saved answers DIFF 0.

Follow-ups: the Custom Column button still accepts Number.Random (CC1); a draw that does not happen on today's rows is not seen; the Delete button on a script row does nothing and shows no message; two order-dependent tests (test_kpi_visual_lifecycle, test_route_requests).

## 13.55 CC1 merged (review PASS, gate PASS) (2026-12-04)

Custom Column (add and edit), the formula bar and Update selected refuse the step that itself draws random values.

Gate: 66,312 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Follow-ups: a draw that does not happen on today's rows is not seen; with a stored volatile step whose draw count varies, an unrelated column can be refused; the new test classes sit below the `unittest.main()` line (pytest runs them).

## 13.56 FB2a merged (review PASS, gate PASS) (2026-12-04)

The generated M for equals / not-equals on number, logical and date columns now uses typed literals, so it means what a typed column means. Stored script text is not rewritten. Hand-typed typed literals in a query with no applied steps still run in the engine.

Gate: 66,397 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Known differences (the step compares CSV text cells as exact strings): "2.50", "02", a leading space or "TRUE" can match differently from the M; the same for a hand-typed typed literal in a query with applied steps, and for pasted generated script. Values over 15 digits and non-canonical stored values keep the old text literal. Real fix (compare by column type) needs Power BI answers.

## 13.57 FB4 merged (review PASS, gate PASS) (2026-12-04)

When the translator and the engine both refuse a pasted step, the editor now shows both reasons. Status text is plain text; engine messages carry no Python type names.

Gate: 66,404 passed, 3 skipped, 46 xfailed, 1 failed only beside other tests and passed alone (test_store_pq_plan_writer::test_cancel_mid_flight_interrupts_and_store_stays_usable); real app 575 measures equal; 831,798 saved answers DIFF 0.

Follow-ups: script-step and Blank Query modes show the engine message uncapped; one type name remains in evaluator.py's answer text.

CALC1 is stopped for a user decision (calculated columns in append and merge outputs).

## 13.58 FLAKY3 merged (review PASS, gate PASS) (2026-12-04)

Test causes: a modal dialog left open by earlier tests swallowed clicks (closed after each test, by hiding); a store cancel test relied on a 10 ms sleep. Product bug found and fixed: cancel-all and close() interrupted the running store request before marking queued ones, so queued requests could run.

Gate: 66,408 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Follow-up: the store interrupt is sent once; one landing before DuckDB starts is lost.

## 13.59 PARAM2 merged (review PASS, gate PASS) (2026-12-04)

A parameter change combined with a step on a parent or on a reference now applies. One earlier reported case (parameter read inside a custom function) did not exist.

Gate: 66,422 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Follow-ups: after a parent step the window shows stale rows for dependents while Apply stores the rebuilt rows (PREVIEW1); a query excluded from report refresh stores what the window showed, which depends on the order of edits; parent step plus child step in one session is still refused.

## 13.60 PREVIEW2 merged (review PASS, gate PASS) (2026-12-04)

A read-only note appears when a saved reference, append or merge preview has not been updated for a parent's changes. The live-refresh attempt (PREVIEW1, branch preview1-stale-dependents) was not merged: three reviews found new lost-session or window-versus-stored cases.

Gate: 66,437 passed, 3 skipped, 46 xfailed; real app 575 measures equal; 831,798 saved answers DIFF 0.

Open: no note when the excluded query in the chain is the one that changed (nothing stored wrongly); excluded-query behaviour (reported by reviews); an append or merge over a numeric calculated column loads no rows after reopen (reported, waits on CALC1 decision).

## 13.61 AXIS1 merged (review PASS, gate PASS) (2026-12-04)

Found while building a report from sample data: `axisLabel` cut every bottom-axis label to 5 characters, so dates read alike. Fixed in 4cab6c0 and 5f3e9df. Review FAIL once (paint freeze on long labels, labels drawn over bars with data labels on, funnel names lost), then PASS. Gate: 66,459 passed, 3 skipped, 46 xfailed; saved answers DIFF 0. Next: AXIS2 (side-bar labels need shared geometry with click hit tests); number formats on import and for measures.

## 13.62 FMT1 merged (reviews PASS, gate PASS) (2026-12-04)

Measure number formats, display only (8d86b73, 9e3c3e1, 16dfae4, 01b181f). Plan review stopped a rounding bug before coding; ribbon review stopped a decimals value being written to another measure. Gate: 66,529 passed, 3 skipped, 46 xfailed; saved answers DIFF 0. Next: chart/gauge/KPI labels use the format; number formats on import; AXIS2.

## 13.63 FMT2 merged (review PASS, gate PASS) (2026-12-04)

Chart, gauge and KPI value labels use the measure format (2e6fae5, a6db3f9, c6d1b40, 5f121d5). Review stopped clipped digits on bar and funnel charts. Gate: 66,609 passed, 3 skipped, 46 xfailed; saved answers DIFF 0. Next: mixed-sign bar click fault; long decimals on share labels; number formats on import; AXIS2.

## 13.64 CLICK1 merged (review PASS, gate PASS) (2026-12-04)

Chart click faults fixed (ebeeea7, 7d1db0a). Review FAIL once (paint changed for all-negative bars, dense charts harder to click). Gate: 66,775 passed, 3 skipped, 46 xfailed; saved answers DIFF 0. Next: CLICK2.

## 13.65 TMP1 merged (review PASS, gate PASS) (2026-12-04)

Test and tool temp data is removed after gate runs (6666440). Gate: 66,781 passed, 3 skipped, 46 xfailed; saved answers DIFF 0.

## 13.66 CALC1 merged (review PASS, gate PASS) (2026-12-05)

Append and merge queries no longer take calculated columns; saved projects with the fault are repaired on open (4e85770). Plan review changed the repair; review FAIL twice on the repair, then PASS. Gate: 66,817 passed, 3 skipped, 46 xfailed; saved answers DIFF 0. Next: CALC2 (calculated table over a calculated column).

## 13.67 CALC2a merged (review PASS, gate PASS) (2026-12-05)

Calculated tables read the model version of their input on every rebuild; deleting, renaming or retyping a calculated column they use is refused; a saved type step that would blank every value takes the input's type with a warning (e2dd000). Review FAIL once on the fix round. Gate: 66,854 passed, 3 skipped, 46 xfailed; saved answers DIFF 0. Next: AXIS2.

## 13.68 AXIS2 merged (review PASS, gate PASS) (2026-12-05)

Side bar and stacked bar category names are drawn whole or fitted (892d3e7). Review FAIL once (trend labels worse, paint 10 times slower with many categories). Gate: 66,900 passed, 4 skipped, 46 xfailed; saved answers DIFF 0. Next: CLICK2.

## 13.69 CLICK2 merged (review PASS, gate PASS) (2026-12-05)

Stacked and 100% charts draw negative segments below zero and select them (1951224). Review FAIL twice (dense clicks, label overprint, unreadable label). Gate: 66,958 passed, 4 skipped, 46 xfailed; saved answers DIFF 0. Next: SHARE1.

## 13.70 SHARE1 merged (review PASS, gate PASS) (2026-12-05)

Percentage labels are rounded and never drawn clipped (8983952). Review FAIL once (labels lost). Gate: 66,978 passed, 4 skipped, 46 xfailed; saved answers DIFF 0. Next: VALUE1.

## 13.71 VALUE1 shipped (2026-12-05)

Plain chart value labels follow the table rule (integers without decimals, else 2 decimals half-even, en-US commas). Unformatted bar labels widen the right pad or are not drawn. Scatter: right pad makes room for the largest X tick, left pad capped at 40%, ticks gain decimals until distinct, integer axes below 1000 unchanged. Commits 4376220, 7668c1e, b0794e4, a0f00eb. Review: FAIL, then PASS. Gate: 67,039 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.72 CALC2b shipped (2026-12-05)

Saving or deleting a calculated column now re-evaluates the DISTINCT calculated tables over the changed values, and what depends on them. A change that would break a healthy table or a relationship is refused. Commits f23e429, 3ee25af (one CALC2a assertion updated on purpose), bfb909a, 29ae144. Review: FAIL, FAIL, PASS. Gate: 67,058 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.73 HANG1 shipped (2026-12-05)

Test setup only: conftest teardown no longer calls the widget modal query on a bare QCoreApplication (segfault); the store table model test fixture now creates a QApplication (a bare core app stayed for the worker process and a later widget test aborted). The product creates QApplication first (main.py). Commits ac3c63c, 22816ab. Gate: 67,058 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.74 COLFMT1 shipped (2026-12-05)

Column number formats (display only): Data view, table visuals, ribbon column tools; project format 97 when used. A format is dropped whenever a step, script, source or dependency change could put other data under the name. Commits 72384bf, 0743042, acd253f, dedebad. Review: FAIL, FAIL, PASS. Gate: 67,135 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.75 CLASH1 shipped (2026-12-05)

Measure names equal to a column name are refused (measures and calculated columns; four controller paths; default names skip them). Rule from SQLBI's article, not checked in Power BI. Commits 1346fef, 0bff6b0, 475ab81. Gate: 67,148 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.76 ALLSEL1 shipped (2026-12-05)

Visual grouping is now applied to the engine as a context transition (evaluate_measures visual_group), the same way SUMMARIZECOLUMNS does it; the separate chart-axis mechanism is removed. ALLSELECTED returns the visual total in tables, charts, matrix and KPI trend. Not compared with Power BI visuals. Commits e692e8d, 152cd80. Review: FAIL, PASS. Gate: 67,166 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.77 BLANK1 shipped (2026-12-05)

Charts add a (Blank) category for fact rows whose key is blank or unmatched, when the axis table is the one side of a direct active one-to-many link. Refusal logic tried in earlier versions was removed. Commits 7a5dd5a, 4b92afe, 35e2430, 710704b. Gate: 67,207 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.78 MULTI2 shipped (2026-12-05)

A related-table column can be added to an empty chart axis after the measure when there is one direct active one-to-many link and the measure's table is certain. Commits 747e881, 8920525. Gate: 67,229 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.79 XFILTER1 shipped (2026-12-05)

A click selection records the visual type and the column it filtered; it is dropped when the visual disappears, changes type, or no longer uses that column, and the report is recomputed. Several per-type rules were tried and removed. Commits 144da95, 33bb331, ab5f70d, 345d643, 0bed83b, 9158188, 7c71a51. Gate: 67,253 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.80 REF1a shipped (2026-12-05)

A whole-query script reads the project's parameters by name (exact or refused); read parameters are locked until the next slice recomputes on change. Commits 8f924e4, 486696e, 6b4101d, e72a8aa. Review failed once (step queries lost parameter editing; old projects and saved projects opening with errors) and passed after two fix rounds. Gate: 67,304 passed, 575 measures equal, 831,798 saved answers DIFF 0. Not compared with Power BI.

## 13.81 PARAM3 shipped (2026-12-05)

Found while attacking the REF1b design: three faults on main. Rule for excluded queries: they follow definition edits made in the session, never data changes. Commits d18c45b, 32f1406, 7f1410e. Review failed twice (parent steps and script edits not reaching excluded dependents; stale cached input in the next session). Gate: 67,323 passed, 575 measures equal, 831,798 saved answers DIFF 0. Not compared with Power BI.

## 13.82 PARAM4 shipped (2026-12-06)

One post-commit rebuild of queries created or re-included in the session; dialog previews and commit baselines are unchanged. Commit 1b6c236 (the first attempt, branch param4, was not merged). Gate: 67,336 passed, 5 skipped, 575 measures equal, 831,798 saved answers DIFF 0. Not compared with Power BI.

## 13.83 VIEW2 shipped (2026-12-06)

Two visible report faults: category labels and the filter pane. Commits 6b7e6d4, a9cc801, f341adc, 6f59162. Review failed three times (names cut to identical stubs; cut labels replacing full ones; cut labels shorter than before). Gate: 67,356 passed, 575 measures equal, 831,798 saved answers DIFF 0. Not compared with Power BI.

## 13.84 M1VAL shipped (2026-12-06)

Found while attacking the REF2 design. Whole numbers above 2^53 stay exact in script steps and custom columns (m_custom_column.cell_to_m). The empty-text half of the first fix was removed after review. Commits fe79332, c53f408. Gate: 67,378 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.85 REF2 shipped (2026-12-06)

A pasted query starting from another query is stored as a reference query plus one m_script step, so existing recalculation covers it. Commits 6208399, b520d8b, cfe12c9. Review failed once (random scripts stored; parameter and library starts refused). Gate: 67,405 passed, 575 measures equal, 831,798 saved answers DIFF 0. Not compared with Power BI.

## 13.86 VIEW3 shipped (2026-12-06)

Right-hand panes: measure names shown, interaction titles wider. Commits 89b6cd0, d9b6529, f9dfd2c, 96b1aeb. Gate: 67,416 passed, 575 measures equal, 831,798 saved answers DIFF 0. Not compared with Power BI.

## 13.87 VIEW4 shipped (2026-12-06)

Smaller field-list check box. Commits 42f7d73, 6e0c229. Gate: 67,422 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.88 VIEW5 shipped (2026-12-06)

Visualizations pane scrolling. Commits dd81eae, c133728, 153bd9b, f8b7cf0. Gate: 67,433 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.89 STALE1 shipped (2026-12-06)

Severe display fault found by a user-workflow test: card, table and matrix bindings never re-ran. One revision moved once per event-loop turn. Commits 922f196, 3eda235. Gate: 67,454 passed, 575 measures equal, 831,798 saved answers DIFF 0. Earlier tests asserted controller returns only, so they could not see it.

## 13.90 TOTALS1 shipped (2026-12-06)

Table totals row. Commits 49122fd, e7a01ae (TABLE0, 2487963, not merged, recorded in HANDOFF.md). Gate: 67,498 passed, 575 measures equal, 831,798 saved answers DIFF 0. Not compared with Power BI.

## 13.91 CALCERR1 shipped (2026-12-06)

Plain refusal sentences for calculated columns instead of raw Python messages (measures.py, calculated-column paths only). Commit 87bd23e. Gate: 67,514 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.92 SPEED1a shipped (2026-12-06)

Memoised per-value filter matching inside one context build and page filter labels. Commit 4685629. Gate: 67,520 passed, 575 measures equal, 831,798 saved answers DIFF 0. Slicer click 554 to 170 ms (5,000 rows, 11 visuals).

## 13.93 XL2a shipped (2026-12-06)

The M engine function Excel.Workbook (Power BI measured: 303 answers in two passes, 277 replayed as tests). Engine only: a pasted query that names Excel.Workbook is still refused with the old text until XL2c. Commits bf454dc, e198695, 4522599, 23b84e0. Gate: 67,919 passed, 575 measures equal, 831,798 saved answers DIFF 0. Known differences: 7 datetime type changes (XL2b), 2 name-equals-table kinds (guess).

## 13.94 XL2b shipped (2026-12-06)

Type changes on Excel data (datetime, date, number, text, cultures), 1904 serials, cell value whitespace rules, empty-row budget. Commits 936e960, da1439c, 26dcf5c. Gate: 67,977 passed, 575 measures equal, 831,798 saved answers DIFF 0. Three LOW findings open (see HANDOFF.md). The app still refuses Excel.Workbook (XL2c).

## 13.95 XL2c shipped (2026-12-06)

Pasted queries read Excel workbooks through Excel.Workbook(File.Contents(path), ...): choose the file, preview, create, save, reopen, refresh. Commits 2480358, 894c906. Gate: 68,007 passed, 575 measures equal, 831,798 saved answers DIFF 0. Power BI comparison of 10 realistic scripts: 464 cells equal. Limits: 350,000 cells, 32 MiB unpacked. Open low items in HANDOFF.md.

## 13.96 CORPA1 shipped (2026-12-07)

Number conversions in the M engine (dates from serials, number to text, Currency/Percentage/Decimal). Commits 3a56e9e, 9752f5a, 9321c20, 237b622. Gate: 68,577 passed, 575 measures equal, 831,798 saved answers DIFF 0. Found by corpus1 (220 realistic scripts over Excel workbooks: 164 equal to Power BI at the first run). Open low items in HANDOFF.md.

## 13.97 CORPA2 shipped (2026-12-07)

The `??` operator, MissingField options, Table.FromList options, Distinct/IsDistinct/RemoveMatchingRows comparers, Combine columns, FindText in records and lists. Commits 0df1acb, 77cc6d4, f133f32, d3ea6e1. Gate: 69,081 passed, 575 measures equal, 831,798 saved answers DIFF 0. Found by corpus1; low items in HANDOFF.md.

## 13.98 JOIN1 shipped (2026-12-07)

Merge Queries in the M engine: Table.Join, Table.NestedJoin and ExpandTableColumn return rows in Power BI's order with Power BI's column kinds; Table.Sort ties follow the .NET introsort; join size guard. Commits 9a50bbc, ed5f6fd, 4399ab9. Gate: 69,624 passed, 575 measures equal, 831,798 saved answers DIFF 0. 481 + 10 saved Power BI join answers replay with 0 wrong values; unmeasured shapes are explicit gaps. Open low items in HANDOFF.md.

## 13.99 CLK1 shipped (2026-12-07)

Clock functions in the M engine: DateTime.LocalNow, FixedLocalNow, FromFileTime, DateTimeZone.LocalNow/UtcNow/Fixed*/FromFileTime and Date.IsIn* / DateTime.IsIn* (Hour, Minute, Second) with Power BI's measured rules; the names Power BI does not have stay unbound. Commits 70ebd18, 87dda35, 8944429. Gate: 69,462 passed, 575 measures equal, 831,798 saved answers DIFF 0. 132 of 156 saved Power BI clock answers replay equal, 24 explicit skips. Open low items in HANDOFF.md.

## 13.100 SORT1 shipped (2026-12-07)

Tie order after Table.Sort: fused top-N for FirstN/Range/MaxN/MinN, AddRankColumn in full sort order, Table.Max/Min last tied row. Commits 015954b, fa00587. Gate: 69,768 passed, 575 measures equal, 831,798 saved answers DIFF 0. 314 saved Power BI probes (265 replayed in tests, 49 workbook rows replayed by hand). Open low items in HANDOFF.md.

## 13.101 KIND1 shipped (2026-12-07)

Column kinds after Expand (table, list, record), SplitColumn, TransformColumns and Table.Combine with columns follow Power BI's declared-type rules. Commits 2bf0105, 7b4764d, 16b56cd. Gate: 70,298 passed, 575 measures equal, 831,798 saved answers DIFF 0. 507 saved Power BI kind answers replay equal. Open low items in HANDOFF.md.

## 13.102 WIRE1 shipped (2026-12-07)

Duration columns and all-null columns of a Power Query script step are stored like Power BI loads them (decimal days; blank any column). Later steps over a stored duration column are refused. Commits cd48223, eb49dd6. Gate: 70,323 passed, 575 measures equal, 831,798 saved answers DIFF 0. 275 Power BI model-load probes. Open low items in HANDOFF.md.

## 13.103 SORT2 shipped (2026-12-07)

Table.Pivot order and cell sums, Table.Group/Pivot/Distinct after Table.Sort follow Power BI's lazy sort. Commits e7bdc6a, eeda08b, d132d1a, 42ab919. Gate: 70,562 passed, 575 measures equal, 831,798 saved answers DIFF 0. 246 saved Power BI probes (153 equal, 56 explicit gaps, 37 workbook rows replayed by hand). Open low items in HANDOFF.md.

## 13.104 FIX3a shipped (2026-12-08)

Table.Pivot aggregators over typed columns and Table.FromColumns over computed lists follow Power BI. Commits 28d6ff6, e65b136, b0a6c09. Gate: 70,826 passed, 575 measures equal, 831,798 saved answers DIFF 0. 242 saved Power BI probes replay equal. Open low items in HANDOFF.md.

## 13.105 FIX3b shipped (2026-12-08)

Date, DateTime, DateTimeZone and Time text parsing follows Power BI's measured rules for six culture settings (analytics_studio/m_engine/date_text.py). Commits 09af4a2, 6dbc94a. Gate: 70,898 passed, 575 measures equal, 831,798 saved answers DIFF 0. 25,615 replay rows equal. Open low items in HANDOFF.md.

## 13.106 FILE1 shipped (2026-12-08)

Csv.Document, File.Contents, Folder.Files, Folder.Contents and Excel.CurrentWorkbook follow Power BI's measured rules, reading only inside a folder the user chooses (analytics_studio/m_engine/csv_document.py, files.py, folder_fns.py). Commits db1dbdf, 2cca865, acf75a9, 565a44a. Gate: 71,205 passed, 575 measures equal, 831,798 saved answers DIFF 0. 89 folder answers replay equal. Open low items in HANDOFF.md.

## 13.107 FIX3c1 shipped (2026-12-08)

Date, DateTime, DateTimeZone and Time `.ToText` with Format and Culture follow Power BI for 18 cultures (analytics_studio/m_engine/date_format.py, culture_data.py, culture_patterns.py, hijri_data.py). Commits c319ee2, 4cf3827, 2900369. Gate: 71,239 passed (one known flaky UI test passed alone), 575 measures equal, 831,798 saved answers DIFF 0. 17,288 saved ToText answers replay equal. Open low items in HANDOFF.md.

## 13.108 FIX3d shipped (2026-12-08)

Change Type of text to Date, DateTime, DateTimeZone and Time follows Power BI's measured rules, equal to the FromText functions in 33,936 measured cells (analytics_studio/m_engine/column_types.py through date_text.py). Commits 3c254ad, a0a7870. Gate: 71,394 passed, 575 measures equal, 831,798 saved answers DIFF 0. 46,952 measured cells replay with 0 different. Open low items in HANDOFF.md.

## 13.109 FIX3c2 shipped (2026-12-08)

Number.ToText, Number.FromText and the text readers of the number types follow Power BI for 28 measured cultures (analytics_studio/m_engine/number_culture_data.py, number_format.py, number.py). Commits 47d5298, f2a58ec, bc6582b. Gate: 71,415 passed, 575 measures equal, 831,798 saved answers DIFF 0. 18,990 measured cells replay with 0 different. Open low items in HANDOFF.md.

## 13.110 CONN1 shipped (2026-12-08)

Power Query names that read a server, an account or a service (306 names) and names that need a local Python, R or Access driver (3 names) are refused with their own plain message and counted apart from other gaps (analytics_studio/m_engine/live_source_names.py, tools/m_coverage_counts.py). Commits 1af7c18, b87af2e. Gate: 71,449 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open low items in HANDOFF.md.

## 13.111 FIX3c3 shipped (2026-12-08)

Number.ToText for en-US and de-DE answers the 43 measured custom formats the older code refused (analytics_studio/m_engine/number.py, number_format.py). Values with more than 15 significant digits or above 1E+15 in those formats are refused for all 28 cultures. Commits 8a603df, 246f444. Gate: 71,476 passed, 575 measures equal, 831,798 saved answers DIFF 0. 18,990 measured cells replay with 0 different. Open low items in HANDOFF.md.

## 13.112 WIRE2 shipped (2026-12-08)

Table.Profile covers number (Int64/number), text-with-nulls and date columns with the measured rules, and duration marks reach later steps for empty duration columns (analytics_studio/m_engine/table_fns.py, m_query_source.py, m_script_step.py). Commits 729c9ac, 156dbbf. Corpus 2: 222 of 234 equal (was 221), corpus 1: 198 of 220. Gate: 71,501 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open low items in HANDOFF.md.

## 13.113 PARQ1 shipped (2026-12-08)

Parquet.Document and Parquet.Metadata (valid-file metadata is an explicit gap) follow Power BI's measured rules (analytics_studio/m_engine/parquet_document.py). Commits d32b0b1, 2227ed9, 2e4cc0f, 3729b2a, e431d0b. 253 of 286 saved answers equal, 16 explicit gaps, 0 different. Gate: 71,788 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open low items in HANDOFF.md.

## 13.114 APP2 shipped (2026-12-08)

The app runs pasted lines that read one Parquet file or one JSON file (analytics_studio/m_query_source.py, m_script_step.py, power_query_m.py). Integer Parquet columns arrive as whole numbers. Commits 8d5d242, a9423b4. Gate: 71,831 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open low items in HANDOFF.md.

## 13.115 FIX4 shipped (2026-12-08)

Fixes from corpus3 (316 new scripts): exact Int64.From of whole doubles, logical null-to-false replace, Date.FromText dd-MMM-yy/dd-MMM-yyyy for en-US, MonthName es-ES, de-DE blank Int64/Percentage text, en-US number-to-text; every unmeasured shape stays refused. Commits e01acf3, 76d2bca. Corpus 3: 295 of 316 equal (was 287). Gate: 71,860 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open low items in HANDOFF.md.

## 13.116 MATH1 shipped (2026-12-08)

Number.Power special values and exact cases, Log base-10 and special cases, hyperbolic and inverse-trig special points follow 6,068 measured Power BI answers; ln/log10 refuse inputs within 0.001 ulp of a rounding midpoint; general Power, Sin/Cos/Tan and general Log base stay refused (not reproducible bit for bit) (analytics_studio/m_engine/number.py). Commits 1cf25b7, 6faa200, 065058d. Gate: 72,250 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open low items in HANDOFF.md.

## 13.117 FIX5 shipped (2026-12-08)

Corpus4 (first 96 function-coverage scripts) found silent wrong values: List.FindText over number and null items, Json.Document big numbers, Record.FieldOrDefault of a null record, Character.FromNumber(null). Fixed from saved Power BI answers; Json.Document keeps a plain number's exact digits up to 20 significant digits as Power BI does (15 new Power BI probes), everything unmeasured refuses (analytics_studio/m_engine/value_fns.py). Commits a1fd378, aa7715e, 4b903d7. Gate: 72,265 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open low items in HANDOFF.md.

## 13.118 FIX6 shipped (2026-12-08)

Eight more silent wrong values from the function-coverage corpus fixed from saved Power BI answers: X.ToRecord(null), Number.RandomBetween bounds, Number.From of spaces, CombineColumnsToRecord column position, Table.Repeat 0, ReplaceRows column types, AggregateTableColumn over an empty nested table (Count, Sum, Average only), typed Record.FromList. Shapes without a saved answer refuse. Commits 96bae9c, c754126, 8665e4a, 169e138. Gate: 72,300 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open low items in HANDOFF.md.

## 13.119 FIX7 shipped (2026-12-08)

Corpus4 table and list refusals fixed from saved and freshly measured Power BI answers: Lines.ToBinary empty list, Table.Min/Max/MinN/MaxN function and condition forms, List.Percentile (bit exact rank form, dates), Table.ReplaceMatchingRows, Table.Contains family, Table.PositionOf family, Table.Partition, Table.SplitAt. Order among equal sort keys in the condition and function forms is not reproducible and refuses. Commits 9460ca3, 244acfd, b7d1571, 943803e, e9efd2a, c330895. Gate: 72,337 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open low items in HANDOFF.md.

## 13.120 FIX8 shipped (2026-12-09)

Safety: try no longer swallows the engine's own refusals. Dates and times read with a culture name, Number.ToText custom formats (three-section and 0.00E+00) and Json.FromValue escaping, durations and dates follow measured Power BI answers (69 probes, all equal); shapes without a measured answer refuse. Commits 02af683, 55e4a5a, dc24429, 474a247, 1714f86. Gate: 72,354 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open low items in HANDOFF.md.

## 13.121 FIX9 shipped (2026-12-09)

Corpus5 (413 dirty real-world scripts: 357 equal) found three silent wrong values, now fixed: column-name de-duplication after a rename function (Power BI's measured model, 44 probes), Comparer.OrdinalIgnoreCase with titlecase letters (refuses), and error cells made by engine refusals (never replaced by null). Commits 563240cc, a8e1676f, 1147bf3d, 00f2c3c8, 703538dc. Gate: 72,368 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open low items in HANDOFF.md.

## 13.122 FIX10 shipped (2026-12-09)

Number text in ten cultures (ar-AE, fr-FR, es-ES, it-IT, pt-BR, en-IN, ru-RU, tr-TR, ja-JP, zh-CN) and fr-FR date text follow Power BI answers measured in 400+ batches (CULT1); ar-AE date text stays refused because Power BI itself crashes on it. Commits b082dfdc, b6a75341, 8537f4fb, 0a03a970, d3496178, aeab3fa8. Gate: 74,668 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open low items in HANDOFF.md.

## 13.123 FIX10d shipped (2026-12-09)

Small safety refusals after the FIX10 review: padded fr-FR time text with glued AM/PM, one-separator fr-FR date text, whitespace-only text in en-GB and de-DE; en-US spaces-only number text is null as measured. Commit 10e2a96f. Gate: 74,702 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.124 FIX11 shipped (2026-12-09)

CORP7 (advanced M patterns: custom and recursive functions, List.Generate/Accumulate, error handling, joins, dates) found 144 of 176 scripts equal to Power BI and one app-visible silent wrong value (try around a lazy Table.SelectRows). Fixed by refusing that shape. Commit f0485644. Gate: 74,717 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.125 FIX12 shipped (2026-12-09)

CORP8 (finance and audit scripts on synthetic data: 20,000-row ledgers, 5,000 invoices, VAT 5% rounding, aging, bank rec, FX, depreciation) found 165 of 199 classified scripts equal to Power BI and one silent wrong value (`try Number.Power(1.05, 10) otherwise 0`). Math refusals (Ln, Log, Log10, Power, Atan2, trig) and the list-range limit are now engine gaps that try and the error-value table functions cannot hide. Commit 372538e4. Gate: 74,725 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.126 FIX13 shipped (2026-12-09)

CORP8 culture refusals now answer like Power BI where measured: Text.From with en-GB, ar-AE, de-DE and fr-FR, Date.ToText with en-AE, Number.ToText and Number.FromText with ar-AE and en-AE, and Date.FromText with day-month-name-year text. 60 reviewer guesses were probed in Power BI (58 equal, 2 corrected). Commits 60ff108e, e70ccc54. Gate: 74,785 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.127 FIX14 shipped (2026-12-09)

Record-state List.Accumulate and List.Generate running balances run beyond 100 rows (20,000 rows in about one second through the app) by forcing the state's own fields each step from step 30. Error fields stay lazy; engine refusals still refuse. Three review rounds closed two silent-wrong-value holes. 40 laziness probes in Power BI (35 equal). Commits 5546ab04, 6ebb6afd, c88a852b. Gate: 74,811 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open items in HANDOFF.md.

## 13.128 FIX15 shipped (2026-12-09)

Running-balance columns through Table.FromColumns (T[Col] typed like Table.Column, list joins typed by Power BI's measured rule, List.Skip keeps the type) and Date.Add* errors for fractional, non-finite, oversized, text and null counts, including the check order (count type before null first argument). 59 reviewer-guess probes in Power BI: 50 equal, 9 conservative refusals. Commits e70486b1, eafa7553, bf86beb3. Gate: 74,884 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.129 FIX16 shipped (2026-12-09)

CORP9 (318 CSV, JSON, text and folder scripts, 246 of 247 value-returning scripts equal to Power BI, no silent wrong value) led to Table.Group with no key columns: one row for a non-empty table, zero rows for an empty one, as Power BI answers (14 probes equal). Commit 0290548e. Gate: 74,899 passed, 575 measures equal, 831,798 saved answers DIFF 0. Open refusals in HANDOFF.md.

## 13.130 FIX17 shipped (2026-12-09)

File-read shapes that the engine already answered like Power BI are now accepted by the app: a path held in a name bound once to a text literal, Csv.Document without options, delimiters ~ and =, Encoding 28591, and Lines.FromBinary, Text.FromBinary and Binary.Buffer of File.Contents. 14 more CORP9 scripts answer (all equal to Power BI), none of the previously answered scripts changed, and a record-field shadowing hole (the prompt could name the wrong file) was found in review and closed. Commits 8f45c980, d1f0b3e4. Gate: 74,939 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.131 FIX18 shipped (2026-12-09)

Changed Type with Locale en-GB (and en-AE) on number columns, and Number.FromText with these cultures, follow Power BI: en-US rules with the culture's own currency symbol, TAB as space, and measured shape tables for sign, percent, symbol and parenthesis orders (936 + 240 + 240 texts measured in Power BI; CULT1 replay 0 differences). `+%5` is now DataFormat.Error everywhere (it answered 0.05 in six cultures). Commits 21c2f170, 3a2760a8, 9aa866f4. Gate: 78,167 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.132 FIX19 shipped (2026-12-09)

Number text under the twelve older cultures follows Power BI on the full sign / percent / symbol / parenthesis / space-or-TAB token grammar (5,040 + 2,680 texts measured in Power BI, 0 differences left; CULT1 replay 0 differences). Generated shape tables in number_shape_verdicts.py; en-US and de-DE consult them first. Commits 9e8822cf, 272d5713. Gate: 93,606 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.133 FIX20 shipped (2026-12-09)

CORP11 (361 Excel workbook scripts, 345 equal to Power BI) found one wrong answer: Excel Table body rows with no row element at the end of the table range are dropped by Power BI, the app kept them as null rows. Measured in 18 probes, fixed in excel_workbook.py. Commit b4ef3f00. Gate: 93,619 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.134 FIX21 + FIX22 shipped (2026-12-09)

Table.Group with Comparer.OrdinalIgnoreCase / Comparer.FromCulture("en-US") answers like Power BI (FIX21). The shared OrdinalIgnoreCase fold was wrong for 990 of 2,909 case-partner pairs (final sigma, newer Unicode letters, Kelvin and Angstrom signs and more) and refused titlecase letters; it now keeps 79 measured code points apart and answers titlecase letters as measured, equal to Power BI on all 3,012 measured pairs (FIX22). Commits 3ac32069, 0a6dbc7c. Gate: 93,692 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.135 FIX23 + FIX24 shipped (2026-12-09)

Queries that read a file are no longer refused when cells hold errors: every error cell (Excel #N/A and friends, failed conversions, M errors) loads as blank in the model with the row kept, as measured by loading tables straight into Power BI's model; previews, steps and reference queries still see the errors (FIX23). Date, time, datetime and duration text with non-ASCII digits is an error as in Power BI, in all measured cultures (FIX24). Commits 5bf75d3b, 4f5b2773, 7d42073d, 176f0ce1. Gate: 93,790 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.136 FIX25 shipped (2026-12-10)

`Json.Document` of a binary reads what Power BI reads: UTF-8, UTF-16 and UTF-32 byte-order marks (a JSON file saved with a BOM is no longer refused), invalid and truncated bytes, the measured encoding arguments, NUL, no-break space, unquoted keys, trailing text after a document, and the exact error messages and `Error.Detail` (Value, Position). 1,673 saved Power BI answers plus 3 fresh random batteries (292/300, 392/400, 398/400 equal; remaining misses are refusals or the test wrapper). Commits 792247ae, f7003a1e, f3f9cb77. Gate: 95,441 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.137 FIX26 shipped (2026-12-10)

A record that lacks a column in `Table.FromRecords`, and a row of the wrong length in `Table.FromRows`, make the whole row an error as in Power BI (the model loads the row blank; sums and filters over it error; Replace Errors leaves it; Remove Errors drops it; AddColumn/TransformRows give the row error). `MissingField.Ignore` raises Power BI's error. Measured by loading tables into the unsaved Power BI model and by about 100 answer-check expressions plus 450 fresh random ones (429 equal, 21 differ only in a lazy direct-read case Power BI itself does not repeat once the table is loaded). Commits a621da0f, 58b26555, 9926b0a3, 77cab4ce, 39b184b9. Gate: 95,836 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.138 FIX27 shipped (2026-12-10)

Error cells stay cell errors: Group By with an error in one group keeps the other groups' values (before every group was an error and loaded blank), Unpivot keeps error cells (a kept-column error makes the whole output row an error; name collisions raise Power BI's error), Fill Down/Up and Split Column keep errors per row, Table.ReplaceErrorValues orders the columns it names as Power BI does. Found with a differential fuzzer of table functions against Power BI (about 1,300 random pipelines). Commits 76c09179, d68c1b79, c9e6e0f5, 160d355f, 6414bf9d, 4c91c91c. Gate: 96,450 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.139 Join, sort, pivot, combine, group fuzz: no engine bug (2026-12-10)

503 random expressions (200 mixed, 150 NestedJoin Inner/LeftOuter/RightOuter/FullOuter, 153 NestedJoin re-read row by row) were run in Power BI and in the engine. The only differences were a Power BI quirk of the direct `Table.Column` read: on a NestedJoin result that is not LeftOuter, the left table's own columns come back in left-table order while the nested column comes back in join order, so the columns of one table disagree about the row order. Every row-wise read (`Table.ToRows`, `Table.ToRecords`, `T{i}`, expand, Buffer, loading into the model) gives the join order, and the engine matches it in 153 of 153 cases. The direct `Table.Column` quirk is not copied (low, rare). No code change, so no gate run.

## 13.140 FIX28 shipped (2026-12-11)

List functions: `List.Union` in Power BI's order and without NaN, built-in comparers that test equality and never order (no more `operator <` errors on mixed kinds or null), range errors of `List.RemoveRange`/`InsertRange` with Power BI's messages (lazy, readable prefix), and lazy `List.Transform` items. Found with a differential fuzz of 300 list/text/record expressions; three review rounds; 390 saved Power BI answers in tests/pq_list_answers.json. Gate: 96,854 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.141 FIX29 shipped (2026-12-11)

Date, time and number conversions: positional format strings of Date.ToText/Time.ToText have no component check (options-record form keeps it, Reason Parameter.Error, token rules measured), Time.FromText ignores a time-only record format, Time.From(datetime), Number.From(duration) = Duration.TotalDays, and Number.Round and its directed variants no longer keep trailing zeros (silent wrong text) or lose the fraction of 16-digit values. Found with a differential fuzz of scalar conversions plus matrices measured in Power BI; three review rounds. Gate: 98,507 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.142 FIX30 shipped (2026-12-11)

Record functions: MissingField.UseNull for RemoveFields, RenameFields and TransformFields, Power BI's field order in ReorderFields when a listed field is missing (silent wrong order before), repeated names in a selector, the argument-shape error messages, Record.FromList with an empty field list or a record type, AddField's delayed argument. Found with a differential fuzz of 300 record expressions plus three matrices measured in Power BI (1,240 saved answers in tests/pq_record_answers.json); two review rounds (round 1 caught a lazy-list regression). Gate: 100,058 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.143 FIX31 shipped (2026-12-11)

Text comparers: `Comparer.FromCulture("en-US"[, ignoreCase])` answered in Text.Contains/StartsWith/EndsWith/PositionOf for pure ASCII text (measured: identical to Ordinal / OrdinalIgnoreCase over all 127 ASCII code points); non-ASCII and other cultures still refuse. Argument-order messages in Text.Range/Repeat/BetweenDelimiters, RenameFields collision-before-missing order, Text.Format lazy items and the wrapped item error. 3,480 saved answers; one review round PASS (3 low unmeasured items measured afterwards). Gate: 103,838 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.144 FIX32 and FIX33 shipped (2026-12-11)

Text.SplitAny(text, "") splits at every whitespace character (the engine returned the text unsplit: silent wrong value); the eleven Text range/count functions convert numbers first, return null for a null text, check the offset before the count, and Text.Repeat/Pad* give Power BI's range messages; Json.FromValue escapes control characters; Text.PadStart/PadEnd with a huge width are refused instead of hanging. 3,629 saved answers (tests/pq_text2_answers.json, tests/pq_text3_answers.json). One Sonnet review PASS; every unmeasured reviewer guess was measured afterwards. Gate: 108,003 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.145 FIX34 and FIX34b shipped (2026-12-11)

Cross-kind ordering in List.Sort/Max/Min/MaxN/MinN/Median and Table.Sort of `any` columns (kind rank before value), lower-middle Median for any list with a non-number (the engine averaged: silent wrong), Max/Min/Median always error with a list or record item, shift counts masked with 63, Number.Bitwise* operand-type messages. 4,921 saved answers; two review rounds; a fresh matrix caught the first coder's wrong shift rule before shipping. Gate: 113,212 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.146 FIX35 and FIX35b shipped (2026-12-11)

Exact 64-bit results for Number.BitwiseAnd/Or/Xor/Not and the shifts beyond 2^53 (the engine rounded them to doubles: silent wrong digits), the container error text of List.Max/List.Min follows the measured rule (first container + running best before it). 1,265 more saved answers (tests/pq_kindorder3_answers.json). Review round 1 FAIL (message rule from three rows), fixed; gate: 114,473 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.147 FIX36 and FIX36b shipped (2026-12-11)

List.Average of durations and times now follows Power BI: first item plus the truncated mean of the differences, with the division done in double for datetimes, durations and times (the engine truncated the plain mean: silent wrong last digit). List.Average of datetimezones now returns a value (mean of the UTC instants shown in the first item's offset) instead of a refusal. 339 more saved answers (tests/pq_avg_answers.json, tests/pq_avg2_answers.json); a fresh 300-row battery with a new seed was equal. Review PASS; gate: 114,812 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.148 FIX37 to FIX37d shipped (2026-12-12)

List literals are lazy like Power BI: an item that raises is raised only when it is read (List.Count, First, Last, index, Reverse, Skip, FirstN, Range, Combine, Zip, Transform, Contains/PositionOf/PositionOfAny/ContainsAny stop at the first hit, Record.FieldValues/ToList, Table.FromList/FromColumns cells), and the functions that do read items (Distinct with nested items, Select, MatchesAll/MatchesAny, Skip/FirstN with a condition, Accumulate, AllTrue/AnyTrue, Text.Combine, Covariance) raise in the measured order; list equality compares items in order up to the shorter length. Removes a silent wrong value (`try L{i} otherwise 0` gave 0 for every item) and many false errors. Two review rounds; unmeasured xfail pins deleted. 1,360 more saved answers (tests/pq_lazy_answers.json, pq_lazy2_answers.json, pq_lazy3_answers.json). FIX37d: a test that depended on the date of measurement now uses today's date. Gate: 116,305 passed, 575 measures equal, 831,798 saved answers DIFF 0.

## 13.149 Audit of all issues and fix plan (2026-12-12, no code change)

Full audit in `docs/plans/2026-12-12-audit-issues-and-plan.md`: gate re-run (pass), ledger recount (35,528 pending DAX refusals, 70 known wrong DAX values), a fresh 479-expression Power Query battery against Power BI (453 equal, 0 silent wrong, 22 refused, 2 engine errors), 45 everyday pasted queries through the app path (39 ran), real-app probes on synthetic 5,000-row and 150,000-row files. The work order changes from fuzz leftovers to: environment fixes, the one silent-wrong item with a known cause (store importer text rules), frequent refusals, then the product gaps (reading a second query in a script, large tables, math functions, live sources in pasted queries). Five decisions wait for the user (section 7 of the audit).

## 13.150 Real-workbook test in the app (2026-12-12, no code change)

One user-supplied accounting workbook (private, not stored here) was run through the real app: import, measures, pasted queries, relationships, visuals, filter, save, reopen, refresh, export. Results and new gaps G10 to G17 are in section 10 of `docs/plans/2026-12-12-audit-issues-and-plan.md`. New tasks: S1.7 (calculated columns through the measure engine), S2.5 (DAX calculated tables), S3.7 to S3.9. Next section: 13.151.

## 13.151 Power BI shipped-file comparison, roles, coder order (2026-12-12, no code change)

Section 11 of `docs/plans/2026-12-12-audit-issues-and-plan.md` lists what Power BI Desktop ships that the app lacks (P1 to P11), the Mac and Linux packaging state, and the order of work. Fable is the Team-Strategist. Coders: Antigravity, then OpenCode, then Haiku. Next section: 13.152.

## 13.152 AUDIT1 locked, table total-row layout fix (2026-12-12, iteration 473)

AUDIT1 (38637a04, 283cc4eb) locks 479 Power Query answers in `tests/pq_audit1_answers.json`. Its gate found `tests/test_totals1.py::test_total_scroll_area_keeps_header_and_one_row` failing on fix37 too: `TableCard.qml` used a fixed `totalMinHeight: 160`. Commit 57ffac56 computes it from `titleRow` and `showingText` implicit heights. Coder Antigravity (OpenCode key expired). Sonnet PASS. Gate PASS. Next section: 13.153.

## 13.153 L1 Mac installer (2026-12-12, iteration 474)

Commit abada0e6: `packaging/analytics_studio.spec`, `packaging/launcher.py`, `packaging/build_mac.sh`, `packaging/README.md`, `--smoke-test` in `analytics_studio/main.py`, `tests/test_smoke_flag.py`. Frozen app from the mounted DMG: SMOKE OK, exit 0. Coder Antigravity. Sonnet PASS. Gate PASS. Follow-up L1b: exclude pyarrow tests from the bundle, keep smoke error text in `build_mac.sh`, handle `QFileOpenEvent` for `.npa`, app icon. Next section: 13.154.

## 13.154 T3 Linux test run and the Linux error list (2026-12-12, iteration 475, no code change)

Containers: colima arm64, 6 CPU, 16 GB (6 GB ran out of memory at 70 %). Source from `git archive HEAD` (tracked files only).
Smoke: `QT_QPA_PLATFORM=offscreen python -m analytics_studio.main --smoke-test` prints SMOKE ENGINE and SMOKE OK once
`libglib2.0-0` (plus X11/xcb/font libs) is installed. Logs: `pbi_scratch/linux_run/*.log.gz` (outside the repo).

Narrowing of the full pytest run (python:3.12-slim, newest libraries: 176 failed, 2 errors, 115,618 passed):
- gate-tested versions (duckdb 1.5.5, pyarrow 24.0.0, Babel 2.18.0) + openpyxl: 19 fixed;
- numpy (needed only by tests that register duckdb Python functions): about 75 more fixed;
- python:3.14-slim with every package at the gate machine's version (PySide6 6.11.2, pandas 3.0.2): 29 left.
Not Linux causes: Python 3.12 pads years below 1000 without zeros in `strftime('%Y')` and refuses `24:00` in
`fromisoformat` (3.14 does both like the Mac), so the app needs Python 3.14; 4 tests fail only as root
(unreadable file, read-only store x2, 300k visual); `fix29` d6_142 and `audit1` key 318 depend on the machine time zone
(pass with TZ=Asia/Kolkata; the tests should pin the zone); `perf_check` and `m_budget` time limits on a slower machine.

Linux error list (Python 3.14, exact gate versions):
- LX-A: last-digit differences from Power BI in LOG10, LOG2 (22 rows of `test_math1`, DAX `big13` LOG10, M `Number.Log10`
  probes) and BETA.INV (`test_iteration246`, `test_iteration253` t178_36): the C math library differs (glibc vs macOS).
- LX-B: 100 % column/bar percent labels: 6 tests in `test_share1_percent_labels.py` (labels not drawn or fewer decimals):
  text width measured with another font (no Arial; Qt warns about the missing family).
- LX-C: `test_fmt1_measure_format.py` 2 tests: pending decimals kept (`#,0.00000%` instead of `#,0.00%`); cause unknown.
- LX-D: `RecursionError` at nesting depth 500 (`test_xml_document_power_bi.py::test_own_depth_500`).
- LX-E: `test_store_session.py` finding7: `The data file does not exist: REBIND_SAME.NPA.DATA`: file-name case on a
  case-sensitive file system.
- LX-F: Parquet nanosecond timestamps read only when pandas is installed (pyarrow returns pandas Timestamps); the gate
  machine has pandas, the app bundles do not, so shipped behaviour differs from the tested one.
Next section: 13.155.

## 13.155 V1 library versions pinned, Mac DMG rebuilt (2026-12-12, iteration 476)

Commit 50b5d594: `requirements.txt` pins the gate-tested versions (PySide6 6.11.2, Babel 2.18.0, pyarrow 24.0.0, xlrd 2.0.2, pyodbc 5.3.0, keyring 25.7.0, duckdb 1.5.5); new `requirements-dev.txt` (openpyxl, numpy, pytest, pytest-xdist); README says Python 3.14; `build_mac.sh` refuses other Pythons and keeps smoke output on failure; pyarrow test files left out of the bundle. DMG rebuilt (266 MB): app from the read-only mounted DMG prints SMOKE OK on PySide6 6.11.2, exit 0. Coder Antigravity (OpenCode key expired). Sonnet PASS (should-fix: spec test filter matches any name with `tests`; no Python check when run from source). Gate PASS. pandas dependency stays open as LX-F. Next section: 13.156.

## 13.156 L3 Linux installer and CI build (2026-12-12, iteration 477)

Commits d7633586, cd77c029: `packaging/build_linux.sh` (PyInstaller onedir, smoke test, tar.gz with `.desktop`, 256 px icon, `INSTALL.txt`; AppImage via appimagetool 1.9.1 pinned by SHA256), Linux branch in `packaging/analytics_studio.spec` (macOS output unchanged), original icon `packaging/icons/analytics-studio.svg` + `render_icon.py`, `.github/workflows/build.yml` (tags `v*` and manual run; macOS arm64 DMG and Linux x86_64 tar.gz/AppImage as workflow artifacts; read-only permissions; no release publishing). Proof: tar.gz (aarch64, 256 MB) unpacked in a clean `debian:trixie-slim` container with no Python prints SMOKE ENGINE and SMOKE OK, exit 0 (planner rerun); AppImage (230 MB) passed the same check in the coder run. Linux builds made on Ubuntu 24.04 need glibc 2.39 or newer. Coder Antigravity (OpenCode key expired). Sonnet PASS twice (L3, L3b). Gate PASS. Open: `.npa` MIME association, actions pinned by SHA, x86_64 build not run locally (CI only). Next section: 13.157.

## 13.157 LX-A LOG10 last digit on Linux (2026-12-12, iteration 478)

Commits 727f9b02, ed18dc11: new `analytics_studio/exact_log.py` `log10_cr` (60-digit Decimal log10, exact powers of ten, cached); used by `m_engine/number.py` (`_log10`, the log10 guard), `dax_math.py` (LOG10, one-argument LOG) and `dax_subnormal.py`. On macOS it calls `math.log10` (equal to the correctly rounded value on 220,000 measured doubles), so Mac answers and speed are unchanged; other platforms use the Decimal path. The Linux log2 rows needed no change (they pass once log10 is exact). Linux container: test_math1, test_m_engine_eval, test_parity_ledger, test_m_budget pass (508). BETA.INV last digit on Linux stays open (LX-A2 list). Coder Antigravity. Sonnet PASS twice. Gate PASS. Next section: 13.158.

## 13.158 LX-T tests independent of the machine (2026-12-12, iteration 479)

Commit d9ebbffc (tests only): three permission tests skip when run as root; `test_fix29` d6_142 and `test_audit1` pin the time zone the saved answers were captured in (Asia/Kolkata) and restore it; `test_store_session` finding7 checks the right answer on case-sensitive and case-insensitive file systems (closes LX-E); `test_exact_log` adds an independent 80-digit check with subnormals. Mac, Mac TZ=UTC, Linux root and Linux user runs pass. New finding LX-G: the DuckDB spill folder is `<gettempdir>/analytics-studio-spill`, per user on macOS but the shared /tmp on Linux (a root-owned folder blocked other users). Test debt: `tests/test_csv_store_import.py` line 801 points at a hard-coded scratch file and always skips. Coder Antigravity. Sonnet PASS. Gate PASS. Next section: 13.159.

## 13.159 LX-F Parquet nanosecond values without pandas (2026-12-12, iteration 480)

Commit 6909c0ed: `arrow_to_pylist` in `m_engine/parquet_document.py` converts ns timestamps (floor to microseconds, also before 1970; time zones incl. DST), time64[ns] and duration[ns] itself, recursing into list, struct, map and dictionary columns; `file_import.py` uses it; non-ns columns still go straight to `to_pylist()`. Results equal today's pandas-present results (measured table in the coder log; Sonnet re-probed with pandas). No pandas import in `analytics_studio/`; `tests/test_parquet_ns_without_pandas.py` (incl. a fresh process without pandas); `tests/test_parq1.py` skips without pandas. Linux container without pandas: 151 Parquet tests pass. Open (low): fixed_size_list and list_view columns of ns types still go through `to_pylist()`. Coder Antigravity. Sonnet PASS. Gate PASS. Next section: 13.160.

## 13.160 LX-G per-user private spill folder (2026-12-12, iteration 481)

Commit 61648229: `store/session.py` spill parent is `<gettempdir>/analytics-studio-spill-<uid>` (POSIX) made with mode 0o700 (repaired if a umask changed it); an existing symlink, non-folder or folder of another uid is never used (lstat) and a fresh `mkdtemp(prefix="analytics-studio-spill-")` is used instead; Windows keeps `analytics-studio-spill`. `_cleanup_spill` accepts the new name forms and still refuses others. Linux container: root run then user run without cleaning /tmp both pass (each user gets its own 0700 folder). Coder Antigravity. Sonnet PASS. Gate PASS. Follow-up LX-G2 (Sonnet should-fix): exact name pattern, remove the empty mkdtemp parent, chmod 0o700 directly. Next section: 13.161.

## 13.161 LX-G2 spill folder review fixes (2026-12-12, iteration 482)

Commit b9c51d2f: spill parent names accepted only as `analytics-studio-spill`, `-<digits>` or the exact 8-character `tempfile.mkdtemp` suffix; the empty mkdtemp fallback parent is removed at cleanup (`os.rmdir`, never a plain or `-<uid>` parent); a wrong mode is fixed with `os.chmod(parent, 0o700)`. Tests for names, cleanup, mode and a restrictive umask. Coder Antigravity. Sonnet PASS (minor: an all-digit mkdtemp suffix leaves one empty folder). Gate PASS. Next section: 13.162.

## 13.162 LX-C format toggles on Linux, TL2 layout test wait (2026-12-12, iteration 483)

LX-C (commit 83305a76, coder Antigravity): cause measured in a Linux container: a Qt Quick `Button` defaults to `Qt.StrongFocus` on Linux (click takes focus) and `Qt.TabFocus` on macOS, so on Linux the click moved focus out of the decimals box, which committed the typed value before `discardTyped()` ran. Fix: `focusPolicy: Qt.TabFocus` on the % and , toggles in `ToolsRibbonControls.qml` (Mac unchanged, Tab still reaches them). Sonnet PASS; should-fix LX-C2: the same focus path for `columnPercentButton` / `columnSeparatorButton` (lines 584, 603) next to `columnDecimalBox`.
TL2 (commit f0554a87, Sonnet fixer: the second failure of the same item): `test_total_scroll_area_keeps_header_and_one_row` failed again on fix37 (4/4). Evidence: at holder height 160 the scroll area kept the geometry of the previous step until a polish pass; 3, 6 or 20 `processEvents` did not run it offscreen; `totalMinHeight` (154) and `showTotal` were right. The test now settles the layout (`ensurePolished()` + geometry snapshot, capped at 50 rounds) before the same assertions; threshold 54 unchanged; QML unchanged. 15/15 + 5/5 runs pass. Sonnet PASS. One gate for both: PASS. Next section: 13.163.

## 13.163 LX-C2 column format toggles (2026-12-12, iteration 484)

Commit c0e16fad: `focusPolicy: Qt.TabFocus` on `columnFormatPercentButton` and `columnFormatSeparatorButton`; `tests/test_colfmt1.py` pins the Mac behaviour (the toggle click leaves typed decimals pending, leaving the box commits them) and asserts the focus policy so Linux fails without the fix. Coder Antigravity, 2 rounds: round 1 hung for an hour in a stand-alone offscreen window probe (`qWaitForWindowExposed`) and made no change; the planner stopped that probe process; round 2 used the test fixtures. Sonnet PASS. Gate PASS. Next section: 13.164.

## 13.164 LX-D deep XML and iterative canonical text (2026-12-12, iteration 485)

Commits 0909e3ff, a7be2276. Measured: `_row` in `m_engine/xml_document.py` used 2 Python frames per XML level and failed at depth 498 on Mac and Linux alike; the Mac test passed only because the globally installed `dash` pytest plugin raises the recursion limit (the gate environment hides recursion limits; run with `-p no:dash` to see them). Through the evaluator `to_canonical` (C stack) broke at depth 900-1000 on the Mac. Fix: `_row`, `_outer` and `to_canonical` use explicit stacks; round 2 (after the gate caught 10 lazy-error lists turned into plain lists, e.g. `List.InsertRange({1,2,3,4,5}, 9, {9})`) iterates containers with `iter()`/`next()` exactly as before, so lazy errors surface as UNREPRESENTABLE again. New test: 1000-deep XML through the evaluator. Sonnet PASS twice (the round-1 review missed the lazy lists; the gate caught it). Gate PASS. Open: `Json.Document` recursive parser (`value_fns.py` `_JsonReader`) fails at depth 332 directly; the M parser stops near 3,000 levels. Coder Antigravity, 2 rounds. Next section: 13.165.

## 13.165 LX-B chart label font on Linux (2026-12-12, iteration 486)

Commits 7a170c8c, 47c87060. Measured: on Linux without font packages "sans-serif" resolved to DejaVu Sans ("53.3%" at 10 px = 31.75 px; Mac Helvetica 28.296875), so 6 percent-label tests drew fewer or no labels. Bundled Liberation Sans Regular and Bold 2.1.5 (SIL OFL 1.1, licence in `analytics_studio/qml/fonts/`; SHA256 checked against the official release archive) and a `fonts.conf` that includes `/etc/fonts/fonts.conf` and prefers Liberation Sans for sans-serif, Sans Serif and Arial; `analytics_studio/fonts.py` sets `FONTCONFIG_FILE` only when unset and registers the fonts, Linux only (round 2 after Sonnet NOT PASS: the first version also acted on Windows). Width on Linux now 28.296875. macOS unchanged. Linux: 360 label/chart tests pass. Coder Antigravity, 2 rounds. Sonnet PASS. Gate PASS.

T3 Linux list status: LX-A, LX-B, LX-C (+C2), LX-D, LX-E (test), LX-F, LX-G (+G2), LX-T done. Open: BETA.INV last digit on Linux; `Json.Document` depth 332; M parser depth about 3,000; Parquet fixed_size_list/list_view of ns types; the gate's global `dash` pytest plugin raises the recursion limit (hides depth bugs). Next section: 13.166.

## 13.166 E0 (audit S1.1): #binary text, Culture.Current, AUDIT1 pins (2026-12-12, iteration 487)

Commit 1c9dded0. Power BI answer check (48 probes, `pbi_scratch/tfuzz/e0/`, locked in `tests/pq_e0_answers.json`): `#binary(text)` follows .NET FromBase64String (space/tab/CR/LF ignored anywhere; length multiple of 4; 1-2 trailing `=`; `-`/`_` refused; empty text = empty binary; else `Expression.Error: Invalid binary encoding.`); `Culture.Current` = "en-US". `m_engine/stdlib.py` `_binary` decodes text strictly; `Culture.Current` bound to "en-US" (same default as the rest of the engine; no app culture setting exists). AUDIT1: key 466 now equal (454 equal); key 451 now refused later by `Json.FromValue` of a binary (R3, task S2.1); the engine text of all 25 non-equal rows is pinned. 10 more Power BI answers (`tfuzz/e0b/`, all equal) are added with S1.2 (E0b). Coder Antigravity. Sonnet PASS. Gate PASS. Next section: 13.167.

## 13.167 S1.2 (audit W2) store grid follows the model load rules; E0b (2026-12-12, iteration 488)

Commits bc84c8df (E0b: 10 more Power BI #binary answers, all equal; CURRENT_CULTURE placeholder note), 8fe9b713, 0e50fdab. `store/table_model.py` shows, sorts, filters and counts TEXT columns of the large-data grid by the model load rule (trailing U+0000..U+0020 dropped, ASCII fold, first-seen spelling by `__rn`), like the normal grid; typed columns stored as text are untouched (round 2 fixed 8 regressions there); stored data and Power Query paths stay raw; spelling lookup only for columns with case or trailing-space variants (105k distinct: 0.100 s, 0.055 s without variants; round 1 was 0.747 s). `test_store_filter_parity.py` strict xfail removed (passes). 5 old tests in `test_store_table_model.py` now use the model-rule reference; Sonnet tied each changed expectation to measured Power BI behaviour (`test_model_text_semantics.py` 35-48, 60-68; `power_query_values.py` 'verified on 2.157.879.0'; REA record lines 1065-1067). `tests/conftest.py` restores the app font after each test class (an emoji font leaked and broke a ribbon test). Open: the Power BI Data view display itself was not probed (only stored model values). Coder Antigravity, 2 rounds. Sonnet PASS twice. Gate PASS. Next section: 13.168.

## 13.168 S0.3 doc cleanup; tasks parked for the VM (2026-12-12, iteration 489)

Commits bb1e59fe, 43f9cf9a (coder Haiku: Antigravity quota exhausted until about 00:45, OpenCode key expired). CLAUDE.md line 3 names the audit plan; HANDOFF.md 3,463 -> 89 lines; old entries and board sections up to 2026-12-09 in `docs/archive/HANDOFF-until-2026-12-09.md` (planner check: all 3,029 non-blank old lines present). Sonnet PASS (should-fix: the Active agent line named a path outside the repo; fixed in this record commit). Gate PASS.
S1.7a is parked on branch `s17a-row-eval` (2 commits, gate PASS, Sonnet NOT PASS on round 2: the saved creation error for extra_31/extra_32 is a read-time wrapper; SELECTEDVALUE/HASONEVALUE missing from the guard). Round 3 needs the VM, which the user has not cleared this session. The parked list is at the top of HANDOFF.md. Next section: 13.169.

## 13.169 S1.4 part 1: lazy lists, saved answers (2026-12-13, iteration 490)

Commits dd897933, 99ff9cba (coder Haiku, 2 rounds). 8 probes fixed from saved Power BI answers; round-1 lazy List.Sort broke 6 FIX34 rows (mixed record/scalar sort must raise at the sort), round 2 sorts eagerly for those. Sonnet PASS x2; gate PASS 116,411 tests, DIFF 0. Open, needs VM: List.Sort key/comparer over mixed keys, container-only sort count, ContainsAll comparer order; X3/X4/X7 and L-z228/229/243 remain.

## 13.170 S1.6 M1: repeated column name message (2026-12-13, iteration 491)

Commit 5edfc82c (coder Antigravity). `_group` uses `_no_repeat_exists`; `_duplicate_column` raises `_exists(new)`. Sonnet PASS; gate PASS 116,416 tests, DIFF 0. Open, needs VM: multi-collision name, key-vs-aggregate order, RowCount laziness; M2, M3 probes.

## 13.171 S2.3 R9: culture month and day names (2026-12-13, iteration 492)

Commit 12e552b2 (coder Antigravity). `_name_culture` serves every culture in `date_format.CULTURES`; `MEASURED_NAME_PAIRS` removed. Evidence: month lists equal saved `ToText "MMMM"` answers (`pq_fix3c1_answers.json` d2_*); direct MonthName/DayOfWeekName answers only en-US, de-DE, fr-FR, es-ES. The other 13 cultures are inferred until the VM can check them. Sonnet PASS; gate PASS 116,436 tests, DIFF 0. R8 parked (needs probes).

## 13.172 S3.1 T1: query scripts read other queries, engine part (2026-12-13, iteration 493)

Commits 1d234155, 8992710e (coder Antigravity, 2 rounds). Design in pbi_scratch/briefs/S31_design.md + S31_attack.log (Sonnet ACCEPT WITH CHANGES). `query_reads`, `_query_thunk`, `query_tables` on `evaluate_m_query`. Order of the rest: T3 edges/stale/cycles/refresh order, T2 controller wiring, T4 corpus. Gate PASS 116,453 tests, DIFF 0.

## 13.173 S3.1 T3+T2: the app lets a query script read other queries (2026-12-13, iteration 494)

Commit e9ebba6a (coder Antigravity). `_source_reads`, `_query_tables_for`, `_refresh_rebuilt_script_cache`, cycle DFS in validate_project. Sonnet PASS with 6 should-fix (T23b). Gate PASS 116,461 tests, DIFF 0.

## 13.174 S3.1 T23b: query reference follow-ups (2026-12-13, iteration 495)

Commits 3511c0cd, f66a3413 (coder Antigravity, 2 rounds). Raw-only script reads, per-query cycle failure at open, KeyError restored, query_reads LRU cache, parameter names excluded from script edges. Sonnet PASS after one NOT PASS (legacy same-name regression). Gate PASS 116,467 tests, DIFF 0.

## 13.175 S3.1 T4: query reference corpus (2026-12-13, iteration 496)

Commit 6c0ac136 (coder Antigravity). 163 cases (seed 3104), app path vs inlined engine: 163/163 equal. Power BI comparison of the same corpus is parked for the VM. Sonnet PASS; gate PASS 116,631 tests, DIFF 0.

## 13.176 S3.2 T1a: IF and VAR/RETURN on store tables (2026-12-13, iteration 497)

Commit 5f23380e (coder Antigravity). Design briefs/S32_design.md + S32_attack.log. Sweep 332 rows (312 same, 20 refused, 0 differ). g1_probe 9/14. Should-fix carried: engine-rule comment in `_eval_cond`, sweep family for bare BLANK() arithmetic, more seeded contexts. Gate PASS 116,662 tests, DIFF 0.

## 13.177 S3.2 T1b: ALL/REMOVEFILTERS on store tables (2026-12-13, iteration 498)

Commits f2b212df, b3cdb821 (Antigravity started, Haiku finished; 2 rounds). `_OuterFilterContextBuilder` engine reference; clear_context in dax_sql/dax_whitelist; original slicer context validated before clearing. Sweep 5,611 same / 0 differ. Open should-fix: pin the allowed refused-guard reasons. Gate PASS 116,685 tests, DIFF 0.

## 13.178 S3.2 T2: SUMX/AVERAGEX on store tables (2026-12-13, iteration 499)

Commits 1fe4e13a, f2584574 (coder Antigravity, 2 rounds). `SUM(expr ORDER BY __rn)`, HUGEINT wrap, `column_decimal_meta` exponent parsing. Sweep 6,061 same / 0 differ. Open: 28-digit decimal guard (engine rounds at 28 digits), HUGEINT overflow message. Gate PASS.

## 13.179 S3.2 T3: 28-digit guard, COUNTROWS(FILTER), MEDIAN on store tables (2026-12-13, iteration 500)

Commit f9d7f001 (coder Haiku; Antigravity out of quota, OpenCode no output; 1 round). Decimal sums refuse past 28 digits, own HUGEINT refusal, MEDIAN via two middle values, COUNTROWS(FILTER) with column predicates. Sweep 175 new rows 0 differ. Thinker PASS. Gate PASS.
Open: sweep rows for the 28-digit guard and IF/VAR/ALL shapes; grouped COUNTROWS(FILTER) key set check.

## 13.180 S3.2 T5 150,000-row probe against the engine + app test (2026-12-14, iteration 501)
Commit b1aa9503 (coder Antigravity, 1 round; probe worked, earlier attempts were interrupted). g1_probe: 13 answered and equal to the in-memory engine (value and type), TOTALYTD refused, all under BACKGROUND_BUDGET_S; new app test through the background card path passes. Thinker PASS. Gate PASS (116,735 passed, DIFF 0).
Open: probe should fail if TOTALYTD ever answers; Power BI answer check and T4 parked for the VM.

## 13.181 FLAKY1 order-dependent tests (2026-12-14, iteration 502)
Commits d74e4560, e8947ce9 (coder OpenCode after Antigravity timed out, 2 rounds). calc2, stale1, totals1 and view2 fixed at the cause (frozen save timestamp, real revision/repaint waits, settle helper; ChartCard.qml gets a read-only `paintCount`); dax_async reported only (own 10 s guard). Thinker PASS round 2; gate PASS (116,735 passed, DIFF 0).
Open: test_controller_dax_async stays on the known-flaky list; no Power BI answer check needed (test hygiene).

## 13.182 S3.6 step 1 profile of measure and visual add (2026-12-14, iteration 503)
Commits 7b032aa6, 4a8f20e9 (coder OpenCode, Antigravity quota out; 2 rounds). `audit/g7_profile.py` + `audit/g7_profile_result.md` + `audit/g7_profile_tables.md`: measure #50 0.22-0.25 s, visual #30 0.41-0.43 s on 5,000 rows; main cost `_refresh_report` re-evaluating everything (guess). No app code changed.
Open: two doc should-fixes in the result file; no Power BI answer check needed (speed only).

## 13.183 Stage UX1 plan: visible defects in the built Mac app (2026-12-14, Team-Planner, no iteration)
Plan: docs/plans/2026-12-12-audit-issues-and-plan.md section 12 (theme, navigator multi-select, custom column errors, ribbon icons, charts, import applied steps; see-tool and full UI audit first).
Queue: /Users/armaan/pbi_scratch/briefs/queue_ux1.txt (UX1.1-UX1.9); VM measuring task parked.
Update (second pass, same day): Studio Driver added as UX1.3 driver core, UX1.4 locators + frozen app, UX1.5 journeys in the gate (section 12.5); old UX1.3-UX1.9 are now UX1.6-UX1.12.

## 13.184 UX1.1 see tool (2026-12-14, iteration 504)
Tools `tools/ui_screenshots.py` and `tools/ui_contrast.py` render every dialog, the Power Query editor tabs and 12 QML screens under a dark and a light palette and report contrast, clipped text, disabled-without-reason, missing icons, tab order; test `tests/test_ux1_see_tool.py`. Baseline: 191 (dark) / 179 (light) low-contrast items; folder /Users/armaan/pbi_scratch/ux1_shots/ux1_1_baseline. Gate PASSED.

## 13.185 UX1.2 chart render mode (2026-12-14, iteration 505)
Tool `tools/ui_charts.py` (`ui_screenshots.py --charts`) renders 17 chart types x all well combos (119 PNGs, report.json, contact sheets); baseline findings: Legend well ignored on column/bar/line/combo, second measure dropped, stacked types empty with two measures. Folder /Users/armaan/pbi_scratch/ux1_shots/ux1_2_charts_baseline/charts.
Thinker PASS in round 4 (3 coder rounds); gate PASSED (pytest 116,743 passed, 0 DIFF, 0 CRASH, 831,798 replayed).

## 13.186 UX1.3 Studio Driver core (2026-12-14, iteration 506)
Package `analytics_studio/drive/` + `tools/studio_drive.py` drive the real app over a local socket (snapshot with auto-findings, click, type, key, drag, shot, logs, wait, stop) through QTest; `--drive` flags in main.py, off by default; test `tests/test_studio_driver.py`. Demo: /Users/armaan/pbi_scratch/ux1_shots/ux1_3_demo/.
Thinker PASS in round 2 (1 fix round); gate PASSED (pytest 116,767 passed, 0 DIFF, 0 CRASH, 831,798 replayed).

## 13.187 UX1.4 stable object names and driver on the frozen app (2026-12-14, iteration 507)
Names added to every interactive control on the journey screens (about 31 Python, 45 QML, plus drive-mode naming of message-box buttons); unnamed controls 0 on all measured screens; `tests/test_ux1_locators.py` added.
The packaged .app builds and the driver runs on it (numpy pinned in build_mac.sh); gate passed (pytest 116,770 passed, 0 DIFF, 0 CRASH).

## 13.188 UX1.5 user journeys with PNG baselines in the gate (2026-12-15, iteration 508)
`tools/studio_journeys.py` and journeys j01..j08 drive the app; 143 steps pass, 20 are expected failures with a `fixed_by`, an unexpected pass fails the gate; 90 baselines, 2.3 MB.
The gate passed (pytest 116,798 passed, 0 DIFF, 0 CRASH); the journeys add about 4 minutes to the gate (3:54 over the last run, over the 2 min limit).

## 13.189 UX1.6 UI and chart audit lists (2026-12-15, iteration 509)
`docs/audits/ux1-ui-audit.md` lists 31 screen problems and `docs/audits/ux1-chart-audit.md` lists 19 chart problems, each with evidence, severity and likely cause, grouped by root cause.
Docs only, no code, so no gate; the lists are the input for the UX1 fix tasks.

## 13.190 UX1.8 one light theme everywhere with contrast tests (2026-12-15, iteration 511)
Added `app_theme.py` (Fusion, light palette, light colour scheme, applied before any window) and token colours in dialogs and QML; `tests/test_ux1_theme_contrast.py` has no allow-list and fails on fix37; contrast 0 low-contrast findings, dark and light renders equal, j01/j05 expect_fail removed.
Thinker round 2 PASS (4 SHOULDs recorded in HANDOFF), gate PASSED (116,811 passed, 0 DIFF, 0 CRASH).

## 13.191 UX1.9 Navigator multi-select tick boxes, Load and Transform with several sheets (2026-12-15, iteration 512)
The previewed sheet was pre-ticked (`import_preview_dialog.py:921`, `:1005`) and Transform was disabled for 2+ ticked sheets (`:599-606`); fixed, with `tests/test_ux1_navigator_multi.py` driving real clicks on the check indicator through the controller entry; j01 expect_fail removed.
Thinker round 1 PASS (2 SHOULDs recorded in HANDOFF), gate PASSED (116,818 passed, 0 DIFF, 0 CRASH).

## 13.192 UX1.10 Custom Column error place, marker, default name, visible reason (2026-12-15, iteration 513)
`CustomColumnDialog` (`local_table_dialogs.py`) shows `message (line L, column C)` in the error token colour, a wave underline at the place, Show error, `customColumnSaveReason` label, default name Custom, auto-close of " ( [ {; `m_custom_column._syntax_error` carries position/line/column; `tests/test_ux1_custom_column_errors.py`; j04 expect_fail removed, j04 baselines re-accepted.
Thinker round 1 PASS (3 SHOULDs recorded in HANDOFF), gate PASSED (116,825 passed, 0 DIFF, 0 CRASH).

## 13.193 UX1.11 Power Query ribbon icons (2026-12-16, iteration 514)
`_fluent_ribbon_icon` / `STRICT_RIBBON_ICONS` in `local_table_dialogs.py`, one accent colour for all Fluent ribbon icons, 15 small reference PNGs replaced by Fluent SVGs, ribbon 7 px shorter; `tests/test_ux1_ribbon_icons.py` covers every tab; j01-j05 baselines re-accepted.
Thinker round 1 NOT PASS (2 MUSTs), round 2 PASS (SHOULDs recorded in HANDOFF), gate PASSED (116,833 passed, 0 DIFF, 0 CRASH).

## 13.194 UX1.12 close-out (2026-12-16, iteration 515)
Audit lists marked (`Status after UX1`): UI 12 fixed / 15 open / 4 changed, chart 0 fixed / 18 open / 1 changed, 3 new defects; journeys dark 6 XFAIL left, 0 FAIL; light 58 FAIL are missing light baselines only.
Built `Analytics-Studio-0.1.0-arm64.dmg` (outside the repo); frozen-app journeys dark 135 PASS, 6 XFAIL, 0 FAIL; user check list written outside the repo.

## 13.195 Stage UX2 plan: fix what UX1 left open, with deadlines (2026-12-16, Team-Planner, no iteration)
Plan: docs/plans/2026-12-12-audit-issues-and-plan.md section 13 (chart Legend, chart axis/wells, import steps on Transform Data and on Load, ribbon polish, disabled-with-reason, layout leftovers, close-out with .dmg); 8 tasks, 32 h of budget, deadlines in briefs/DEADLINES.md.
Queue: /Users/armaan/pbi_scratch/briefs/queue_ux2.txt; import type rules are from the UX1.7 survey, not measured (VM parked; Q_UX1_P_measure_types.md kept).

## 13.196 UX2.1 chart Legend works on all splitting chart types (2026-12-16, iteration 516)
Branch ux2-1-legend merged into fix37 (55d51910, c02e9d27, d2c9f610, 69015f65): the Legend well splits clustered column/bar, line, area, funnel, pie and donut in the data path; j06 chart_column_series, chart_line_series, chart_area_series pass without expect_fail; j07 dark baselines re-accepted by user decision.
Gate: pytest 116,838 passed (1 flaky passed alone), journeys 161 PASS / 5 XFAIL / 0 FAIL, 0 DIFF, PARITY GATE PASSED. Open SHOULDs are in HANDOFF.md.

## 13.197 UX2.2 chart date axis, two measures without an axis, pie wells (2026-12-16, iteration 517)
Branch ux2-2-axis merged into fix37 (df312df8, abdc63fe, 2dae7764, dfbfd84f, f2e7709b): Date axis grouped by Year in date order, two measures with no axis draw both, pie wells Legend/Details/Values/Tooltips, default title follows the type; rules from docs, not measured. j06 dark baselines re-accepted by user decision.
Gate: pytest 116,851 passed, journeys 161 PASS / 5 XFAIL / 0 FAIL, replay DIFF 0 / CRASH 0, PARITY GATE PASSED. Open SHOULDs are in HANDOFF.md.

## 13.198 UX2.3 import Applied Steps on Transform Data (2026-12-16, iteration 518)
Branch ux2-3-import-steps merged into fix37 (d935886e, 60399078, 0a7a1348, 96ba79f2): new op transform_column_types (Changed Type) and promote_headers stored as steps; Source and Navigation are read-only rows from the source record; j02 applied_steps_import passes without expect_fail. Our own j04/j05 baselines re-accepted (dark under the standing OK, light with user approval); rules from the survey, not measured.
Gate: pytest 116,863 passed, journeys 162 PASS / 4 XFAIL / 0 FAIL, replay DIFF 0 / CRASH 0, PARITY GATE PASSED. Open SHOULDs are in HANDOFF.md.

## 13.199 UX2.4 partial: j01 Costs follows Power BI (2026-12-16, iteration 519)
Merged: j01 Costs expectations (title row promoted, 6 rows, expect_fail lines removed), gate pass (pytest 116863 passed, journeys 166 PASS). Open: Load steps (branch ux2-4-import-load, switched off), 8 gate failures to fix, CSV with number/date columns; see HANDOFF.md.

## 13.200 UX2.4b Load shows the import steps (2026-12-17, iteration 520)
Merged: Load stores the plain form, the query presents Source, Navigation, Promoted Headers, Changed Type on top; Close & Apply and the Advanced Editor keep the plain form while the import steps are unchanged (commits 3b11db3d, 154a953f, 0c93bd0f, d5fbd780). Thinker round 4 PASS; gate pytest 116890 passed, journeys 166 PASS 0 FAIL, DIFF 0 CRASH 0.
Open: deleting an import step is refused by the column-name guard (reworded message); see HANDOFF.md.

## 13.201 UX2.5 Ribbon and chrome polish (2026-12-17, iteration 521)
Merged: Get data on one line with its tooltip inside the window, one File entry (the menu-bar File is removed; the ribbon File tab is kept), pane headers one size, "Close & Apply" shown with the `&`, Tools and Help tabs with width and ribbons, 9 commands with their own glyph, profile header "Valid 100%" unclipped, labels Using Locale / Move / Capitalize Each Word (Power BI wording from docs, not measured). Coder = Sonnet fixer by user decision 2026-12-16; Thinker PASS; dark and light journey baselines j01, j02, j03, j04, j05, j07, j08 re-accepted after the Thinker read old/new/diff (light with the user's OK 2026-12-17).
Open: Get data tooltip not seen rendered (no hover in studio_drive); Visualizations header about 5 px higher than Filters/Data; Get data focus ring in j01; Rows group collapses at 800 px.

## 13.202 UX2.6 Every disabled control says why (2026-12-17, iteration 522)
Merged d8446332: shared reason helpers for dialogs and QML, tooltips plus visible lines on Get Data Connect and dialog OK buttons, placeholders "Not available in Analytics Studio."; disabled_without_reason 16 -> 0 (ui_screenshots) and 0 in the driver on Report, Data and Model views (empty and two tables). Gate PASS (pytest 116917).
Open: UI-031 default-button metric still 6 (default is on the hidden button box); Share wording; QML check needs a visible reason; duplicate text in Main.qml and ModelView.qml.

## 13.203 UX2.7 Layout and leftovers (2026-12-17, iteration 523)
Merged b9156f4e: driver resize, Filters pane 176 px with no duplicate combo, Conditional Column Tab order and row heights (1-4 clauses), Model view compact buttons and type icons, Calendar label and combos, table borders, Custom Column placeholder, auto-close and error-marker SHOULDs; j01, j04, j05, j06, j07, j08 baselines re-accepted. Gate PASS on the 4th run (pytest 116933, journeys 166 PASS).
Open: journeys sensitive to load (j07, j08 light PQ tabs); placeholder still suggests Text.Clean on a numeric column; Model view gap above Model diagram; Share clipped and Quick measure contrast.

## 13.204 UX2.8 Close-out: audit lists re-marked, fresh .dmg, user check list (2026-12-17, iteration 524)
Commit cf61c9ca (docs only): `Status after UX2` column in docs/audits/ux1-ui-audit.md and ux1-chart-audit.md; UI 10 FIXED / 6 CHANGED / 3 OPEN, chart 7 FIXED / 5 CHANGED / 7 OPEN; NEW-4 to NEW-7 added. Journeys 255 PASS, 0 XFAIL, 27 FAIL (all missing light baselines); frozen app (dark) 141 PASS; .dmg /Users/armaan/pbi_scratch/pkgbuild/Analytics-Studio-0.1.0-arm64.dmg; check list /Users/armaan/pbi_scratch/UX2_USER_CHECKLIST.md.
Open: see the HANDOFF status line for iteration 524.

## 13.205 Stage UX3 plan: data transfer first, then what UX2 left open (2026-12-17, Team-Planner, no iteration)
Plan: docs/plans/2026-12-12-audit-issues-and-plan.md section 14 (data transfer sweep + fixes, transfer gaps, stacked charts + chart tool pixel check, chart wells/renderers, Power Query editor leftovers, Report/Model leftovers, journey stability + light candidates, close-out with .dmg); 8 queued tasks, 33 h of budget, deadlines in briefs/DEADLINES.md.
Queue: /Users/armaan/pbi_scratch/briefs/queue_ux3.txt; Q_UX3_7b (27 new light baselines) is not queued and needs the user's OK; coder = Sonnet fixer from round 1 (assumed continuation of the 2026-12-16 decision).

## 13.206 UX3.1 data transfer sweep + first fixes (2026-12-17, iteration 525)
Branch ux3-1-transfer merged into fix37 (6 commits, coder = Sonnet fixer, 2 rounds, Thinker round 2 PASS, gate PASS: pytest 116944 passed, journeys 166 PASS, replay DIFF 0). Sweep 88/21/0 to 100/9/0; delete/edit/move of import steps on a Load query, CSV delimiter detection, Column2/Column1 header names fixed; DT-002, DT-004, DT-006, DT-008, DT-009, DT-010 open in docs/audits/ux3-data-transfer-gaps.md.

## 13.207 UX3.2 transfer gaps (2026-12-17, iteration 526)
Branch ux3-2-transfer-gaps merged into fix37 (DT-002 fixed; coder = Sonnet fixer, 3 short rounds; Thinker round 2 PASS; gate PASS: pytest 116950 passed, journeys 166 PASS, replay DIFF 0). Sweep 100/9/0 to 106/7/0.
DT-004 parked on ux3-2-dt004-parked (changes saved projects: open re-types from the raw file); DT-006/008/009/010 need a Power BI answer check.

## 13.208 UX3.3 stacked charts + chart tool pixel check (2026-12-18, iteration 527)
Branch ux3-3-charts-stacked merged into fix37 (6 commits, coder = Sonnet fixer, 2 rounds, Thinker round 2 PASS, gate PASS: pytest 116968 passed, journeys 166 PASS, replay DIFF 0). NEW-4, NEW-5, NEW-6, CH-006, CH-012, CH-016 addressed; dark j06 baselines re-accepted for 5 charts.
Open: category plus two values on a stacked type draws only the first value; store-path date axis not touched.

## 13.209 UX3.4 chart wells, canvas legends, renderer fidelity (2026-12-18, iteration 528)
ChartCard.legendEntries plus tools/ui_charts.py reading it (legend_unknown 29 -> 0); scatter sorted legend, one-ring markers, Size well; pie/donut two measures give two slices and a legend; waterfall colours/axis/Total bar; ribbon opaque columns with bands; line-clustered column Column legend; stacked area alpha 0.9. Thinker PASS round 1; gate: pytest, real app and replay green, journey step green after re-accepting 5 own dark j06 baselines.
Open: Small multiples not offered (no renderer); pie with Legend plus two Values drops the second; waterfall legend chip colour; Total bar has no number label.

## 13.210 UX3.5 Power Query editor leftovers (2026-12-18, iteration 529)
Home Close & Apply is a visible default QPushButton; Query Settings buttons have icons or are text links (missing_icon 12 -> 0, no_default_button 6 -> 5, clipped_text 0); Custom Column placeholder uses the real column types; UI-024 measured, no change. Thinker round 1 NOT PASS on two points, resolved (open item for the default on the other five tabs; j03 failure was a run collision); gate: pytest 116,996 passed 0 failed, real app 575 equal to Power BI 0 different, journeys 166 PASS 0 FAIL, replay 831,798 answers 0 DIFF 0 CRASH, PARITY GATE PASSED (after one first-round gate: 2 test import errors and 11 journey steps, fixed or re-accepted).
Open: no visible default on Add Column, Help, Tools, Transform, View tabs; faint default ring.

## 13.211 UX3.6 Report and Model view leftovers (2026-12-18, iteration 530)
clipped_text findings name the control and its needed/visible width; Home ribbon fits 1280 (Quick measure, Sensitivity, Publish visible), Share 66 px with the shared placeholder wording, Get data label 11 px; Model view gap above the diagram about 120 -> 16 px and the Manage relationships reason shown; disabled QML controls need a reachable reason; one source for the two-tables text; all six Report ribbon tabs clipped_text 0 at 1280x800. Thinker round 3 PASS (rounds 1 and 2 NOT PASS: Quick measure hidden by ribbon overflow, then a cut Modeling label); gate: pytest 117,010 passed 0 failed, real app 575 equal to Power BI 0 different, journeys 167 PASS 0 FAIL, replay 831,798 answers 0 DIFF 0 CRASH, PARITY GATE PASSED (after re-accepting 12 own baselines of j01, j07 dark, j08).
Open: UX2.5 SHOULDs (Visualizations header, Get data focus ring, Rows group at 800 px), Data view 500-rows hint clipped at 1280, j08 notes not stored in summary.json.

## 13.212 UX3.7 journeys stable under load, failing step named, light candidates (2026-12-18, iteration 531)
Journey data folder exclusive (flock), load-only waits 180 s under --gate, gate prints JOURNEY FAIL <jNN> <palette> <step>: <reason>; j07+j08 dark+light 3 of 3 beside pytest load and a twin run (34 steps PASS each); 27 light candidates (j02 3, j06 22, j07 2) in briefs/UX3_7_light_request.md, none accepted.
Open: light baselines need the user's OK (Q_UX3_7b); SHOULD: j07 fieldTable_sales waits ungated outside --gate.

## 13.213 UX3.8 close-out: sweep, re-render, audit lists marked, .dmg, check list (2026-12-18, iteration 532)
Sweep 106/7/0; UI counts clipped 0, missing_icon 0, no_default_button 5; charts well_missing 13 (Small multiples only); journeys 257 PASS, 27 FAIL (all no light baseline); frozen app 142 PASS; audits: UI 24 FIXED/5 CHANGED/2 OPEN, charts 14/5/0, transfer gaps 5 FIXED/5 OPEN; NEW-8..NEW-11; .dmg built, check list /Users/armaan/pbi_scratch/UX3_USER_CHECKLIST.md.
Open: light baselines need the user's OK (Q_UX3_7b); DT-004/006/008/009/010; UI-024, UI-031; Small multiples.

## 13.214 UX3.7b light journey baselines (2026-12-18, iteration 533)
23 of 27 light baselines created for j02 (2), j06 (19), j07 (2) after the user's OK; Thinker read all 27, 4 wrong and not accepted (j02 advanced_editor_text 'Column2' vs 'Column 2'; j06 chart_lineStackedColumn_drawn, chart_lineClusteredColumn_drawn, chart_matrix_drawn empty visuals). Verify run 69 PASS, 4 FAIL (no baseline).
Open: fix those 4 journey steps then accept; gate light list (parity_check.py:411-416) not changed.

## 13.216 UX4.1 number types and documented transfer rows (2026-12-18, iteration 534)
Import rules 2 per imported source (grouped numbers, Name_1 repeated headers h0128, all-blank column `any`); rules-1 records unchanged; format_version 99 only for rules-2 projects. Sweep 117 PASS / 0 GAP; gate PASS (117037 passed); Thinker PASS.
Open: store Changed Type pattern rejects `12,34`/`1,5`/`1,2,3` (store/pq_plan.py:153); `any` shows the text icon; DT-009/010 KEPT from docs, not measured (Q_UX4_P).

## 13.217 UX4.2 data transfer sweep round 2 (2026-12-18, iteration 535)
Sweep c01..c35 PASS 157 / GAP 15 -> PASS 172 / GAP 11 / CRASH 0; fixed DT-013 (Excel date-time, rules 2), DT-014 (Append unions columns), DT-015 (CSV file origin); gate PASS (117047 passed, DIFF 0); Thinker PASS.
Open: DT-011/012 nested JSON and XML (need Record/List/Table cells, planner decision), DT-016/017/018/019/020 (docs/audits/ux3-data-transfer-gaps.md).

## 13.218 UX4.3 charts (2026-12-18, iteration 536)
Stacked / 100% charts with a category and 2+ values (segments + default legend), Small multiples for column / bar / line, store-path Date axis by Year or Month, j06 combo and matrix steps draw; chart tool well_missing 13 -> 10, gate PASS (117084 passed, DIFF 0), Thinker PASS.
Open: NEW-9 pie Legend date + text, NEW-11 scatter ticks, Small multiples on other types and large tables, stacked combo value axis (docs/plans UX4 section 15).

## 13.219 UX4.4 Power Query editor default ring, Data view hint, j02 Column2 (2026-12-18, iteration 537)
Close & Apply default ring 1.02:1 -> 4.7:1 (accent, 2 px); ui_screenshots no_default_button 5 -> 0 with the hidden-tab rule named (Power BI Close & Apply on Home only, from docs, not measured); Data view hint wraps (clipped_text 0 at 1280 and 1000); j02 advanced_editor_text dark re-accepted + light created; gate runs light j01, j02, j04, j05, j06, j07; gate PASS (117089 passed, DIFF 0; 4 MB baseline cap kept by lossless recompression); Thinker PASS.
Open: restrict the hidden-tab rule to powerQueryCloseApplyButton (ui_screenshots.py:253); Data view header Refresh clipped at 1000 px; j02 preview header clipped 'osts by regio'.

## 13.221 UX5.1 cleaning sweep (2026-12-18, iteration 538)
`tools/clean_sweep.py` + `docs/audits/ux5-cleaning-gaps.md` (CL-001..CL-022): PASS 572 / GAP 7 / CRASH 0 / MISSING 53 (38 DISABLED) / UNCHECKED 16; 8 end-to-end families with Data view cells and chart totals; light PNGs only (one light theme since UX1.8). One app fix: a text command on an import-typed column is refused when added (CL-005, `tests/test_ux5_clean.py`).
Open: UX5.3 (class V rows CL-001/002/006/016/017/018), UX5.4 (class M: CL-007/008/009/014/019/020), measure q01-q12, CL-001, CL-003 on Power BI when the VM check is cleared.

## 13.222 UX5.2 chart sweep (2026-12-19, iteration 539)
`tools/chart_sweep.py` + `docs/audits/ux5-chart-gaps.md` (CG-001..CG-018): 28 types x 13 shapes, PASS 2820 / GAP 172 / CRASH 0 / N/A 489 / MISSING 25; one app fix (CG-004 value axis on stacked and 100% area), j06 stackedArea and area100 baselines re-accepted (dark, light). Two sweep checks corrected, `ui_content` (OCR) added.
Open: the class D groups CG-001/002/003/007/008/009/010/018 (next: a chart-fix task), CG-005/011/013..017 class L, S09 UI pass, gauge target clip check.

## 13.223 UX5.3 cleaning wrong values (2026-12-19, iteration 540)
CL-001 (Text Before / After / Between Delimiter with a missing delimiter: no refusal; measured tx2_84/83/112/365) and CL-002 (a new Custom Column keeps its inferred number/date/boolean type; M check follows Changed Type) fixed; class V sweep GAP 3 -> 0, total PASS 577 / GAP 4 / CRASH 0; old-project fixture tests/fixtures/ux53_old_project.npa unchanged; j04 column_added re-accepted (dark, light), gate PASS: pytest 117110 passed / 246 skipped / 54 xfailed in 1515 s, 831798 Power BI answers replayed DIFF 0 CRASH 0, journeys in the gate PASS.
Open: CL-003 (Power BI probe), q01-q12, SHOULD: saved decimal_number Custom Column on a whole column shows 'M formula unavailable' (power_query_m.py:4246-4250).

## 13.224 UX5.4 cleaning missing commands (2026-12-19, iteration 541)
Extract, Date, Rounding, Format commands (one table, pq_column_commands.py) on Transform and Add Column, five Split Column items enabled; sweep PASS 577 -> 582, MISSING 53 -> 43; Thinker round 2 PASS, gate PASS (pytest 117197, 831798 Power BI answers DIFF 0 CRASH 0); no baseline re-accepted.
Open: Statistics, CL-009 Standard/Scientific/Trigonometry/Information, Date Age/Week/Quarter/Year starts, End of Month on date/time, CL-006/013/014/020; names from docs, not measured.

## 13.225 UX5.5 charts drawn wrong or empty (2026-12-19, iteration 542)
Class D fixes CG-001, 002, 003, 004 (line/stacked column), 006 (switches), 007, 008, 013, 018; sweep GAP 172 -> 67, PASS 2820 -> 2935, CRASH 0; Thinker round 3 PASS; gate PASS, pytest 117239 passed / 246 skipped / 54 xfailed in 1519 s (the first gate run had 4 failing tests that pinned the old alphabetical order, fixed in efb56cfe and ac31ee09), 831798 Power BI answers replayed DIFF 0 CRASH 0, journeys in the gate PASS; j06 and j07 baselines re-accepted dark and light (16 files, intended); old-project fixture tests/fixtures/ux55_visuals_project.npa.
Open: pie/donut order with a measure, ribbon axis, CG-009/010/011/012/014/015/016/017, large-table path draws the first value field only (a notice was reverted: it refused old projects); defaults from docs, not measured.

## 13.226 UX5.6 chart looks and end-to-end rows (2026-12-19, iteration 543)
Class L fixes: bar last tick, line markers on a crowded axis, pie of hundreds of slices, line/area label layout, Column legend auto-show, map placement message, table/matrix hover tooltip, funnel 600 categories, shape map message, CL-017 date-time text; chart sweep GAP 67 -> 51 (PASS 2951), clean sweep GAP 4 -> 3 (PASS 583), CRASH 0; Thinker PASS (0 MUST, 3 SHOULD); gate PASS (second run; pytest 117263 passed).
Open: CL-022 (always-on scroll bar needs a j08 re-accept), CG-005 (blank label, locked BLANK1 tests, planner decision), CG-015, ribbon axis / ribbon_S09, table/matrix_S13 resize clip, CL-016, CL-018; Thinker SHOULDs: area markers, columnHoldsDateTime first row only, tick clamp overlap; Power BI rules from docs, not measured.

## 13.227 UX5.7 close-out: sweeps, gap lists, check list (2026-12-19, iteration 544)
Full re-run, offscreen, synthetic data: clean PASS 583 / GAP 3 / CRASH 0, charts PASS 2951 / GAP 51 / CRASH 0, journeys 282 PASS / 2 FAIL (j06 chart_matrix_drawn lost the app connection; 128 of 128 PASS when j06 runs alone). Gap lists re-marked: CL fixed 7 / open 13 / partly 2, CG fixed 8 / open 5 / partly 5; no gate (docs only); check list `/Users/armaan/pbi_scratch/UX5_USER_CHECKLIST.md`.
Open: the list for UX6.1 is in the HANDOFF.md status line (CL/CG ids, NEW-UX5-1..4).

## 13.228 UX4.5 Report view chrome: type scale, pane headers, chevrons (2026-12-19, iteration 545)
Type scale tokens 12/11 px, equal pane headers, one chevron on table selectors, Get Data placeholder size, Small multiples hint fit; Data pane kept at 160 px so chart cards keep their size (j06 unchanged); baselines j01, j07, j08 re-accepted. Gate PASS (pytest 117270 passed, 831798 Power BI answers DIFF 0, journeys 240 PASS).
Open: Arrange ribbon group then hide the in-window bar on macOS, Model button ribbon style (UI-028), Sum button size, Data view chevrons, Data pane name elision, Rows group at 800 px.

## 13.229 UX4.6 Visual header: Focus mode, Show as table, Sort (2026-12-19, iteration 546)
Selected chart shows Focus mode and More options; Focus mode with Back to report (Esc), Show as table from the chart's own series, Sort descending/ascending saved on the visual (old projects unchanged); j06 baselines re-accepted (header replaces the Selected label). Gate PASS (pytest 117285 passed, 831798 Power BI answers DIFF 0, journeys 240 PASS).
Open: header on hover, Sort by another field and table sort, Show as table for map/scatter/gauge/KPI, More options menu theming and active-sort mark, headerMode reset on page change, plain-run j06 matrix step flake.

## 13.230 UX4.7 Table and matrix conditional formatting (2026-12-19, iteration 547)
conditional_formats on a table or matrix visual (Background color, Font color, Data bars), Cell elements Format card, format_version 100 only when a visual carries one; Thinker PASS with sampled colours and bar widths; gate PASS second run: pytest 117306 passed / 246 skipped / 54 xfailed in 1498 s, 831798 Power BI answers replayed DIFF 0 CRASH 0, journeys in the gate 240 PASS / 0 FAIL; gate 16:43-17:08 (failed on 2 test names), re-run 17:09-17:34.
Open: matrix scale across the whole field, table scale over all rows, default contrast and bar colour, rules / field value / icons / Web URL styles.

## 13.231 UX4.8 Close-out (2026-12-19, iteration 548)
Sweep 172 PASS / 11 GAP / 0 CRASH, journeys 282 PASS / 2 FAIL (j06 chart_matrix_drawn flake), audit lists marked after UX4 (UI 26 FIXED / 5 CHANGED, chart 14 FIXED / 5 CHANGED, transfer 11 FIXED / 7 OPEN / 2 KEPT; commit d4142c98), .dmg built, frozen app 141 PASS / 1 FAIL (same flake), user check list written.
Open: see HANDOFF.md iteration 548 (DT-011/012, DT-016..020, Small multiples on 8 types, NEW-9, NEW-11, NEW-12, NEW-13, j06 flake). Docs only, no gate.

## 13.233 UX6.1 UX5 leftovers (2026-12-19, iteration 549)
Cleaning sweep PASS 586 / GAP 1 / CRASH 0 (was 583 / 3), chart sweep GAP 51 -> 50 full at round 1, about 24 after rounds 2-4 (slice verified); gate PASSED (117360 pytest, 240 journeys), Thinker PASS, j06 ribbon/scatter/table baselines re-accepted.
Open: e15 sweep expectation (ticked order), CL-009/010/012/013/014/015/022, CG-005/012/015, matrix_S03, table_S13/matrix_S13 resize; details in HANDOFF.md iteration 549.

## 13.234 UX6.2 Chart leftovers (2026-12-20, iteration 550)
Small multiples on 11 more chart types (sweep S14 62 PASS with plain-Python panel totals, S15 stacked-combo axis, NEW-9, NEW-11), combo axis spans stack + line, NEW-9 pie Legend one field, NEW-11 scatter round ticks, CG-008 matrix Date rows; gate PASSED on the second run (117383 pytest, 240 journeys; the first run failed on 8 combo tests, fixed in round 2), Thinker PASS, j06 pie/donut/scatter baselines re-accepted.
Open: large-table Small multiples (refusal message only), separate combo secondary axis, scatter panel tick thinning, CG-008 fixture test, UI-024 rest; details in HANDOFF.md iteration 550.

## 13.235 UX6.3 Nested JSON / XML cells (2026-12-20, iteration 551)
DT-011 and DT-012 closed: Record / List / Table cells from JSON and XML, Expand dialog and M steps, text placeholder on load, old projects unchanged; sweep c16 / c17 compare every cell with plain-Python tables; Gate PASSED (second run; the first run failed on 3 tests of tests/test_power_query_m_editor.py: the new Table.ExpandListColumn branch called _parse_name on a call expression, fixed in f46d3bd0, no test expectation changed): pytest 117408 passed / 246 skipped / 54 xfailed, 1 flaky test (tests/test_async_report.py::test_interactive_filter_slots_async) failed beside others and passed alone; 831798 Power BI answers replayed DIFF 0 CRASH 0; journeys in the gate 240 PASS / 0 FAIL; gate runs 01:47-02:13 and 02:16-02:43; full sweep not re-run after round 2 (slice only).
Open: cell preview pane test and PNG, dialog checkbox tick, sort / filter on Record columns, XML root attributes and namespaces; details in HANDOFF.md iteration 551.

## 13.236 UX6.4 Data transfer leftovers DT-016..DT-020 (2026-12-20, iteration 552)
SQLite tick tree, Excel Tables and defined names (Kind column), refresh that loses a typed column fails and keeps data, http for loopback only, Source + Navigation steps for new Parquet / JSON / XML / SQLite imports; transfer sweep PASS 190 / GAP 0 (was 172 / 11); Gate PASSED first run (117436 pytest, 831798 Power BI answers DIFF 0, 240 journeys).
Open: Navigator Name column width, sweep c20 / c21 depth, hard-coded paths in the new test, dark Navigator PNG; details in HANDOFF.md iteration 552.

## 13.237 UX6.5 Slicer styles (2026-12-20, iteration 553)
Vertical list / Tile / Dropdown, Single select, Select all, Search, number and date Between (two boxes + slider, saved slicerRange) with Format pane Slicer settings; Format pane combo width-0 bug fixed (affects the generic Format card layout); gate PASSED third run (117481 pytest, 831798 Power BI answers DIFF 0, 240 journeys); slicer sweep 97 PASS / 1 GAP (S03, also on fix37) / 0 CRASH.
Open: combo text clipped, Select all / Search toggles drawn as empty boxes, light palette not re-themed in the driver, Between stores every value as a pick; details in HANDOFF.md iteration 553.

## 13.238 UX6.6 Drill down / up (2026-12-20, iteration 554)
Date hierarchy (Year, Quarter, Month, Day) and multi-field X-axis hierarchy with Drill up, Drill down mode, Go to next level, Expand all down one level in the visual header; saved keys drillLevel/drillPath/drillMode/drillExpanded; large table refuses with a message; sweep S17 35 checks PASS; gate PASSED on the second run (first run: one bare-controller KeyError fixed in round 2).
Open: pie/donut/treemap drill, 5 SHOULDs (drill up to level 0 on a large table, Jan vs January, glyph contrast, hand-edited path); details in HANDOFF.md iteration 554.

## 13.239 UX6.7 Analytics pane lines (2026-12-20, iteration 555)
Constant / Average / Min / Max / Median / Percentile lines on column, bar, line and scatter and a Trend line (least squares) on line and scatter, with colour, style and data label; saved key analyticsLines; lines follow slicers and filters, also on the large-table path; empty-state text for types without lines; sweep rows S18 (49 checks) and tests/test_ux6_analytics.py (21 tests); Power BI rules from docs, not measured.
Open: Trend on column and bar, light-theme PNGs, pixel tests for line and bar value lines; details in HANDOFF.md iteration 555.

## 13.240 UX6.8 final sweeps (2026-12-20, iteration 556)
Transfer 190/0/0, clean 586/1/0 (0 after the e15 expectation fix), charts 3168/22/0, screens counts equal to UX4.8; 0 CRASH, 0 PASS -> GAP in the app.
Fixes: clean_sweep e15 (UX6.1 CL-003 tick order) and ui_charts scatter S1 (UX6.1 CG-010 one point per Details/Legend value); tools and docs only, Thinker PASS, no gate (no app code).

## 13.241 UX6.9 close-out (2026-12-20, iteration 557)
Source journeys 284 steps PASS (dark + light), frozen app 142 PASS (dark), .dmg `/Users/armaan/pbi_scratch/pkgbuild/Analytics-Studio-0.1.0-arm64.dmg`; lists: CL 13 FIXED / 1 CHANGED / 8 OPEN, CG 14 / 2 / 2, DT 18 FIXED / 2 KEPT / 0 OPEN, UI 26 FIXED / 5 CHANGED, NEW-9 and NEW-11 FIXED; new defects NEW-UX6-1 .. 6 (NEW-UX6-1 saved Small multiples opens unsplit). Docs only (commit 15ece53f), no gate; check list `/Users/armaan/pbi_scratch/UX6_USER_CHECKLIST.md`.

## 13.243 UX7.1 daily-use journeys and OPEN_ITEMS.md (2026-12-20, iteration 558)
New `tools/daily_journeys.py` + `tools/daily/*.py` (43 core journeys, `DAILY_USE_JOURNEYS.md`): core journeys 33/43 (76.7 %), report.json per run; `OPEN_ITEMS.md` holds 86 rows (OPEN 64, NEEDS-PBI-CHECK 10, FIXED 9, DECIDED-KEEP 3), 10 of them J-Dnn rows for the failing journeys.
No app code changed, no gate (tools, tests, docs only); Thinker re-derived 9 journeys by hand; 3 doc MUSTs fixed by the Runner, 5 SHOULDs open.

## 13.244 UX7.2 defects a daily user meets first (2026-12-20, iteration 559)
Slicer Format pane text and switches, dialog tick boxes, Navigator Name column, drill up to the top and click on a drilled label (controller.py, Main.qml, import_preview_dialog.py), large-table second-value-field notice; `tests/test_ux7_defects.py`. Core journeys 35/43 (81.4 %); full gate PASS (117,565 pytest, 0 DIFF, journeys 240 PASS).
D09 and D29 were journey-flow corrections (listed apart, Thinker signed off); the D34 Total row was taken out (rule 4); open: J-D27, J-D35, J-D38, J-D34 (NEEDS-PBI-CHECK), OI-012, OI-039 to OI-043.

## 13.245 UX7.3 clean commands still missing (2026-12-20, iteration 560)
Reverse Rows, Statistics, Standard, Scientific, Information, Trigonometry, Fixed decimal / Percentage types, Date Only and the clock Date Filters built on measured functions (branch ux7-3-clean-commands, 8 commits + 6 round-2 commits, merged fast-forward); sweep inventory PASS 7 -> 34, MISSING 9 -> 5, DISABLED 33 -> 19; ribbon folds new Add Column buttons into a More menu at narrow widths.
Gate: pytest 117,723 passed, Power BI answer replay 831,798 (DIFF 0, CRASH 0), journeys 240 PASS. Open: OI-044..OI-054 in OPEN_ITEMS.md.

## 13.246 UX7.4 chart wells and commands (2026-12-20, iteration 561)
Trend line on column and bar, combo secondary axis (off by default), waterfall Breakdown well, treemap Legend well, drill on pie / donut / treemap (branch ux7-4-chart-commands, 6 commits + j06 baselines, merged fast-forward); chart sweep slice PASS 1231 -> 1270, MISSING 6 -> 3, GAP 10 unchanged (app fixes 42 rows, expectation changes in the sweep 0 rows, 5 test expectation edits listed in HANDOFF).
Gate: pytest 117,743 passed (2 tests flaky under load, passed alone), Power BI answer replay 831,798 (DIFF 0, CRASH 0), journeys 246 PASS. Open: OI-055 to OI-064 in OPEN_ITEMS.md.

## 13.247 UX7.5 conditional format rules, field value, icons; header on hover and sorting (2026-12-20, iteration 562)
Rules and Field value styles, Icons kind, default text/bar contrast, header on hover, Sort by another field, table header sort, Model buttons in the ribbon style (branch ux7-5-report-format, 7 commits, merged fast-forward; `between` removed after Thinker 1, rule 4); Thinker 2 PASS.
Gate: pytest 117,779 passed, Power BI answer replay 831,798 (DIFF 0, CRASH 0), journeys 246 PASS. Open: OI-065 to OI-073 in OPEN_ITEMS.md.

## 13.248 UX7.6 Multi-row card and Card (new) with several values (2026-12-20, iteration 563)
Multi-row card (new type multiRowCard), Card (new) with one callout tile per field, Format pane callout size / name / layout, type switches keep fields, sweep rows S20, feature journey F01 (branch ux7-6-cards, 4 commits, merged fast-forward); Thinker PASS, no round 2.
Gate: pytest 117,798 passed, Power BI answer replay 831,798 (DIFF 0, CRASH 0), real app 575 equal / 0 different, journeys 246 PASS. Open: OI-074 to OI-080 in OPEN_ITEMS.md.

## 13.249 UX7.7 Drill through to a detail page (2026-12-20, iteration 564)
Page setup (Drill through well, Keep all filters, saved as drillThrough), right click on a data point > Drill through > page with a drill-through filter, Back, large-table refusal, sweep rows S21, feature journey F02 (branch ux7-7-drill-through, 5 commits, merged fast-forward); Thinker NOT PASS round 1 with one MUST (rule 4 default) resolved by an OPEN row, no round 2.
Gate: pytest 117,829 passed, Power BI answer replay 831,798 (DIFF 0, CRASH 0), real app 575 equal / 0 different, journeys 246 PASS. Open: OI-081 to OI-084 in OPEN_ITEMS.md.

## 13.250 UX7.8 Every sweep and all daily journeys on the UX7 code (2026-12-20, iteration 565)
Transfer 190 / 0 / 0, clean 635 PASS / 0 GAP / 0 CRASH / 5 MISSING, charts 3259 PASS / 22 GAP / 0 CRASH / 490 N/A / 22 MISSING, UI 56 screens equal to UX6.8, core journeys 35/43 (81.4 %), F01 F02 PASS; 0 regressions, 0 CRASH; app fixes 0 rows, expectation changes 7 rows (branch ux7-8-sweep-fixes, tools only, no gate).
Thinker NOT PASS on one open MUST (relabel unmeasured `order` N/A rows, OI-088); hidden gaps OI-085 to OI-087, SHOULDs OI-089. Report: briefs/UX7_8_compare.md.

## 13.251 UX7.9 Stage UX7 close-out (2026-12-21, iteration 566)
Core journeys source 35/43 (81.4 %), frozen app 35/43 (same 8 FAIL, no packaging defect); source studio journeys 290 PASS, frozen 145 PASS; .dmg built 00:00 (smoke OK); OPEN_ITEMS final 139 rows (OPEN 77, NEEDS-PBI-CHECK 31, FIXED 27, DECIDED-KEEP 4); no code, no gate (docs only).
Thinker NOT PASS on one carried MUST (OI-088 relabel of unmeasured `order` rows); OI-090, OI-091 added; check list UX7_USER_CHECKLIST.md written; Team-Planner called back.

## 13.253 UX8.1 Journeys D44-D58 and driver gaps D06 / D15 / D23 (2026-12-21, iteration 567)
Tools, tests and docs only, no gate. Daily journeys: core-43 38/43 (88.4 %), core-N 53/58 (91.4 %); 15 new journeys PASS, D06 / D15 / D23 newly measured PASS; 5 FAIL (D27, D34, D35, D37, D38) already on the open list.
Thinker PASS (0 MUST, 6 SHOULD). New open rows J-D06b, J-D23b, J-D47, J-D48, J-D49. Expectation changes 0 rows in D01-D43.

## 13.254 UX8.2 App defects behind the failing daily journeys (2026-12-21, iteration 568)
D27 chart over a saved relationship, D38 typed number filter, matrix / table Totals switches (default off), driver click offset + hover (D37), OI-039, OI-023. Gate PASSED on the second run (first run: one real regression, fixed); Thinker PASS (round 1 NOT PASS 0 MUST, round 2 PASS, round 3 PASS). core-43 43/43 (was 38/43), core-N 58/58 (was 53/58); expectation changes 4 rows.
Open: OI-092 to OI-097 (store path, matrix Min/Max fallback, Total column off-screen, Power BI default NEEDS-PBI-CHECK, no bar-level hover, order-dependent driver test).

## 13.255 UX8.3 Cleaning rows still MISSING: Week of Month, Start / End of Week, End of Day, Duration, Transform > JSON (2026-12-21, iteration 569)
Built (measured keys in the commits): the four Date commands, the Duration type and group (Days, Hours, Minutes, Seconds, Total Days / Hours / Seconds), Transform > JSON. Inventory MISSING 5 -> 5, DISABLED 19 -> 15, PASS 16 -> 22; core-43 43/43, core-N 58/58; gate PASSED; Thinker PASS (0 MUST, 3 SHOULD).
Open: OI-098 Invoke Custom Function, OI-099 NEEDS-PBI-CHECK names, OI-100 rest of Duration, OI-101 SHOULDs, OI-102 store tables and decimal days.

## 13.256 UX8.4 Chart rows still open: saved Small multiples, exact ticks, table / matrix resize, card combo and tile label, treemap labels, Between handles, UNCHECKED rows (2026-12-21, iteration 570)
Built (measured or plain-Python expectations): parts A to F above. Chart slice PASS 936 -> 939, GAP 7 -> 4, N/A 157 -> 135, UNCHECKED 0 -> 22 (app fixes 2 rows, expectation changes 23 rows); core-43 43/43 (100 %) (before 43/43), core-N 58/58 (100 %) (before 58/58); gate PASSED; Thinker PASS (0 MUST, 1 SHOULD).
Open: OI-088 (default order, NEEDS-PBI-CHECK), OI-103, OI-104, OI-105 (NEEDS-PBI-CHECK), OI-106 (DECIDED-KEEP).

## 13.257 UX8.5 Report page tooltips (2026-12-21, iteration 571)
Built: Tooltip page type (320 x 240, marked in the tabs), Format > Tooltips (Default / Report page) on column, bar, clustered and stacked charts, hover popup with the tooltip page (card, table / matrix, chart) filtered to the hovered category plus the source visual's filters; F03 feature journey PASS; gate PASSED (pytest 117941); app fixes: new feature, expectation changes 2 test rows (Tooltips group, tooltipPageContent refusal site).
Open: OI-107 (NEEDS-PBI-CHECK), OI-108 (line / pie), OI-109 (store values), OI-110 (SHOULDs).

## 13.258 UX8.6 Bookmarks pane and Selection pane (2026-12-21, iteration 572)
Built: View > Selection (eye toggle, saved `hidden` per visual) and View > Bookmarks (Add, apply, Update, Rename, Delete; captures page, slicer selections, ranges, page / visual / report filters, hidden visuals; saved as `report.bookmarks`); apply skips and reports deleted visuals / pages; F04 feature journey PASS; core-43 43/43, core-N 58/58; gate PASS (second run, after a 10 -> 11 px text fix).
Open: OI-111 (NEEDS-PBI-CHECK), OI-112 (groups, navigator, buttons, Sync slicers, layer order), OI-113 (SHOULDs).

## 13.259 UX8.7 Sweeps and daily journeys re-run on the UX8 code (2026-12-21, iteration 573)
Tools / docs only, no gate. Transfer 190/0/0; clean 650/0/0 (5 MISSING, 15 DISABLED, 16 UNCHECKED); charts 3261 PASS / 19 GAP / 0 CRASH / 362 N/A / 21 MISSING / 129 UNCHECKED (honest, the Thinker rejected pie_S01 data_labels PASS); core-43 43/43 (100 %), core-N 58/58 (100 %), F01-F04 4/4; 0 CRASH, 0 regressions. Compare: briefs/UX8_7_compare.md.
Open: OI-114 (stale ui_click_selects N/A), OI-115 (104 order rows PASS on docs), OI-104 (pie 6 %), J-D23b retry.

## 13.260 UX8.8 UX8 close-out: journeys on source and frozen, .dmg, check list (2026-12-21, iteration 574)
Docs only, no gate. core-43 43/43 (100 %) source and frozen, core-N 58/58 (100 %) source and frozen, F01-F04 4/4; studio journeys 290 steps source / 145 frozen all PASS; .dmg /Users/armaan/pbi_scratch/pkgbuild/Analytics-Studio-0.1.0-arm64.dmg (286 MB, smoke OK); Thinker PASS, 5 documentation defects fixed; OPEN_ITEMS 80 OPEN, 36 NEEDS-PBI-CHECK, 47 FIXED, 5 DECIDED-KEEP.
Open: OI-094, OI-101, OI-113 (UX8 SHOULDs, see OPEN_ITEMS.md); check list /Users/armaan/pbi_scratch/UX8_USER_CHECKLIST.md.

## 13.262 UX9.1 12 user journeys D59-D70, expected values first (2026-12-21, iteration 575)
Tools, tests and docs only, no gate. user-12 8/12, core-58 58/58 (100 %), core-N 66/70 (94.3 %); FAIL D60 (report), D64 (report / project), D66 (model), D70 (report), all app defects; app fixes 0, expectation changes 1 (summary line test). Commits a0c0a1ce (A, before any run) 35ab3571 3dc62d87.
Open: J-D60, J-D64, J-D66, J-D70, OI-116, OI-117, OI-118 (NEEDS-PBI-CHECK), OI-119.

## 13.263 UX9.2 report canvas: the UX9.1 report / model FAILs and OI-094, OI-093, OI-113, OI-084, OI-110 (2026-12-21, iteration 576)
Full gate PASS (second run; first run failed two registry tests, fixed in e3fb964b). user-12 12/12 (was 8/12), core-58 58/58 (100 %), core-N 70/70 (100 %); app fixes 4 journeys (D60, D64, D66, D70) + 5 items, user_expect.py unchanged, 5 existing tests adapted and listed apart. Commits 17101f0a faa38fa4 b6eb1da3 fd0dbe6c 53325e3d 59478bc4 931ca1e5 5f721976 07aa94ff d9ad0b73 f004cc2f e3fb964b.
Open: OI-116, OI-120, OI-121 and OI-122 (NEEDS-PBI-CHECK), OI-123.


## 13.264 UX9.3 Power Query: Invoke Custom Function, Unpivot Other Columns arrow, second preview column, wide Data view (2026-12-21, iteration 577)
Full gate PASS (second run). Part A none; Invoke Custom Function PASS (one parameter), J-D23b, J-D47, CL-022, OI-049, OI-101 (first half) closed; clean MISSING 5 -> 4, PASS 650 -> 660; user-12 12/12, core-58 58/58, core-N 70/70; app fixes 2 journeys + 5 items, expectation changes 2 (D23, D47 steps), user_expect.py unchanged. Commits 2fcec925 c94db2fb d27e5462 1bb0ec17 eb459de7 7d3784c7 63792f5f 10244ad7 eb1f6da2 f4214988 cf111734 184eb6a5 9cf42183.
Open: OI-124 and OI-127 (NEEDS-PBI-CHECK), OI-126 (two-parameter function).

## 13.265 UX9.4 Charts: Default hover popup, tooltip pages on line / pie, waterfall Breakdown and click-through sweep rows (2026-12-21, iteration 578)
Full gate PASS (second run). Part A none; OI-096, OI-103, OI-108, OI-114 closed; chart slice PASS 791 -> 798, MISSING 3 -> 0; app fixes 0 rows, expectation changes 4 rows, newly measured 6 rows; user-12 12/12, core-58 58/58, core-N 70/70.
Open: OI-129 (NEEDS-PBI-CHECK popup layout), OI-128, OI-130, OI-131, OI-132, OI-133.

## 13.266 UX9.5 Buttons, Page and Bookmark navigators (2026-12-21, iteration 579)
Full gate PASS (second run). Insert > Buttons (Back, Bookmark, Blank), Action card, Page navigator, Bookmark navigator built; F05 PASS; user-12 12/12, core-58 58/58, core-N 70/70, F01-F05 5/5; app fixes 0 rows, expectation changes 1.
Open: OI-134 (NEEDS-PBI-CHECK activation rule and defaults), OI-135, OI-136, OI-112 (sync slicers, groups).

## 13.267 UX9.6 Sync slicers (2026-12-22, iteration 580)
Full gate PASS (second run). View > Sync slicers pane (Sync and Visible per page), synced slicer filters the synced pages, bookmark applies it once, F06 PASS; user-12 12/12, core-58 58/58, core-N 70/70, F01-F06 6/6; app fixes 0 rows, expectation changes 0.
Open: OI-137 (NEEDS-PBI-CHECK paste prompt, pane wording), OI-138 (sync groups, Between), OI-139 (delete_page prune), OI-112 (the rest).

## 13.268 UX9.7 Answer-check pack and sweeps (2026-12-22, iteration 581)
Pack of 56 items built, not run; sweeps transfer 190/0, clean 660/0, charts 3282/19/129 UNCHECKED, core-58 58/58, user-12 12/12, core-N 70/70, F01-F06 6/6.
No gate (tools, tests, docs). Open: OI-140, OI-141, OI-142; chart click-test harness fixed 02186b97.

## 13.269 UX9.8 UX9 stage close-out (2026-12-22, iteration 582)
Source and frozen journeys: core-58 58/58, user-12 12/12, core-N 70/70; .dmg built; OPEN_ITEMS 94 OPEN, 41 NEEDS-PBI-CHECK. No gate (docs only).

## 13.271 UX10.1 User journeys D71-D82 (2026-12-22, iteration 583)
core-58 58/58, user-12 12/12, new-12 6/12, core-N 76/82; FAIL D74 D75 D79 D80 D81 D82, all missing features; app fixes 0, expectation changes 1.
No gate (tools, tests, docs). Open: J-D74, J-D75, J-D79 to J-D82, OI-148, OI-149.

## 13.272 UX10.2 Report canvas and charts (2026-12-22, iteration 584)
D79 PASS, OI-139, OI-140, OI-145 (most types), OI-128, OI-135 (a)(d); new-12 7/12, core-N 77/82; full gate PASS on the second run. Open: OI-150 to OI-154.

## 13.273 UX10.3 model and large file (2026-12-22, iteration 585)
Rename in the Data pane, measure matrix and related sums over relationships; D74 D75 D81 PASS, D82 open (OI-155). Full gate PASS, new-12 10/12, core-N 80/82.

## 13.274 UX10.4 Power Query (2026-12-22, iteration 586)
OI-126, OI-101, OI-117, OI-048 fixed; OI-158 to OI-161 added. Full gate PASS; clean sweep 667 PASS; core-N 80/82 (D80, D82 open).

## 13.275 UX10.5 Undo and Redo on the report (2026-12-22, iteration 587)
One recorder, shortcuts and two buttons; D80 PASS. Full gate PASS on the second run; OI-162 to OI-165 added; new-12 11/12, core-N 81/82.

## 13.276 UX10.6 sweeps and journeys on the UX10 code (2026-12-22, iteration 588)
Transfer 190/0/0, clean 667/0/0, charts honest 3279/22 GAP, core-N 81/82, F 6/6; no app change, no gate.
New OI-166 (DAX measure draws nothing on ribbon and both stacked areas), OI-167; 3 rows closed by re-check.

## 13.277 UX10.7 close-out of stage UX10 (2026-12-22, iteration 589)
Full chapter gate PASS; .dmg built; core-N 81/82 source and frozen; OPEN_ITEMS 101 OPEN, 42 NEEDS; OI-168, OI-169 added.
Check list written outside the repo; Thinker click-path findings applied.

## 13.279 UX11.1 large-table journeys D83-D93 and store sweep (2026-12-22, iteration 590)
Tools, tests, docs only; task check: fast. large-11 0/11; store sweep SAME 2, REFUSED 73, DIFFERS 0, CRASH 0 of 75; OI-170 to OI-175, J-D83 to J-D93 added.
Failures by cause go to UX11.2 (cards, column values, fields), UX11.3 (scatter, matrix), UX11.4 (relationship), UX11.5 (Duration).

## 13.280 UX11.2 the store answers a large-table visual with grouped rows (2026-12-22, iteration 591)
Task check: fast + sample. D82, D84, D92 PASS, large-11 2/11; store sweep SAME 42, REFUSED 33, DIFFERS 0, CRASH 0 of 75; OI-012, OI-155 fixed; OI-176 to OI-179 added.

## 13.281 UX11.3 the daily visuals draw on a large table (2026-12-22, iteration 592)
Merged d67ded17, task check: fast + sample. Store sweep 62/13/0/0 (was 42/33/0/0); D87 PASS; D83, D85, D86, D88, D93 still FAIL (OI-173, OI-174, OI-184).

## 13.282 UX11.4 large table related to small tables (2026-12-22, iteration 593)
Wide joined copy in the store; relationship dialog, fields, filters, slicer and clicked bar work; task check: fast + sample, merged at 0ab79960.
D90 still fails its 10 s matrix limit (19.2 s, OI-196); open rows OI-191 to OI-200.

## 13.283 UX11.5 filters and drill on a large table, Square Root NaN (2026-12-22, iteration 594)
Row-condition filters, slicer on the grouped field, drill and NaN cells; task check: fast + sample, merged at 6be5f37b.
D83 (time) and D91 (large-table Duration, OI-102) still fail; open rows OI-201 to OI-209.

## 13.284 UX11.6 large-table sweeps and journeys re-run (2026-12-23, iteration 595)
Store sweep 74/1/0/0; charts unchanged; large-11 4/11, core-N 86/93; task check: fast, merged at f5771852.
chart_sweep exit segfault fixed (e34c36f5); open rows OI-211, OI-212.

## 13.285 UX11.7 chapter close, large tables (2026-12-23, iteration 596)
Full chapter gate PASSED on ba94002b; .dmg built; large-11 4/11 and core-N 86/93 on source and packaged app; OPEN 132, NEEDS-PBI-CHECK 42.
No app change; check list UX11_USER_CHECKLIST.md outside the repo; OI-213 added.

## 13.287 UX12.1 timing harness and honest mark check (2026-12-23, iteration 597)
Tools and driver only: busy_s, tools/large_timing.py, ChartCard lastMarkCount; large-11 7/11 (test-tool fixes D83, D86, D93), core-58 58/58. Task check: fast.
Next (UX12.2): repeated worker queries per click, waterfall Breakdown (423 SQL), table and matrix add.

## 13.288 UX12.2 a report change touches only what changed (2026-12-23, iteration 598)
Refresh keeps store answers whose key is unchanged and remembers the last 32 by key; matrix add 13 -> 1 requests, Format switch 6 -> 0. Task check: fast.
Left: filter-click queries (OI-217), Table LIMIT (OI-182), 1,000,000-row load (OI-216).

## 13.289 UX12.3 several tables beside a large one; large-table Duration (2026-12-23, iteration 599)
Small files load after the large one; unrelated and small-only tables work; Duration is stored as exact days. Task check: fast + sample.
Left: background wide copy with Cancel (OI-195), OI-192, OI-197, OI-200, OI-221.

## 13.290 UX12.4 last refusals, Show as table everywhere, missing marks (2026-12-23, iteration 600)
D85 and D88 pass; store sweep 91 SAME, 4 REFUSED, 0 DIFFERS, 0 CRASH of 95. Task check: fast + sample.
Left: OI-180 (rest), OI-202, OI-203, OI-189, OI-207, OI-229.

## 13.291 UX12.5 timing, sweeps and journeys on the UX12 code (2026-12-23, iteration 601)
large-11 11/11, core-N 94/94, store 91/4/0/0 of 95, charts 3282 PASS / 20 GAP / 0 CRASH; no app change. Task check: fast.
Left: OI-215, OI-216, OI-217, OI-232 to OI-235.

## 13.292 UX12.6 chapter close-out, Large tables, fast (2026-12-23, iteration 602)
Full chapter gate: run 1 FAILED (81 convert-sweep tests that listed five types after UX12.3 added Duration; fixed in tools and tests, app fixes 0), run 2 PASSED. .dmg built; frozen app large-11 11/11, core-N 94/94, D94 PASS; studio journeys 290 steps PASS.
Left: OI-216, OI-217, OI-234 to OI-240; check list /Users/armaan/pbi_scratch/UX12_USER_CHECKLIST.md.

## 13.294 UX13.1 triage of the open list, test-only rows, quit check (2026-12-23, iteration 603)
OPEN 135 -> 85 (triage 92; FIXED 9 test or tool rows, opened OI-241 and OI-243). Quit paths: 11 x 10 runs, 0 crashes. Task check: fast; app fixes 0, expectation changes 1 (tool), test-tool fixes 9.
Left: groups for UX13.2 to UX13.5 in briefs/UX13_groups.md; OI-241, OI-243, OI-212 (c), J-D06b, OI-086.

## 13.295 UX13.2 large tables: measure drill, kept whole-table answers, refusals (2026-12-23, iteration 604)
OPEN 85 -> 81; store sweep 92/4/0/0 of 96; 100k slicer 0.21 s, page filter 0.65 s, bar click 0.49 s. Task check: fast + sample. Left: OI-217 (star, 1m), OI-218, OI-202, OI-180, OI-244, OI-245.

## 13.296 UX13.3 visuals: second measure, cut-off numbers, marks, export (2026-12-23, iteration 605)
OPEN 81 -> 75 (FIXED 7, re-check 1, NEEDS 1, opened 3); chart slice 533/0/0; store sweep 92/4/0/0 of 96; daily 14/14. Task check: fast. Left: OI-068 rest, OI-247, OI-248, OI-249, 'then' list.

## 13.297 UX13.4 cleaning, model and window: silent losses, unclear errors, controls out of reach (2026-12-23, iteration 606)
OPEN 75 -> 63 (FIXED 12, re-check 1, NEEDS 1, opened 2); clean sweep 667/0/0; daily 15/15; sample replay 0 DIFF. Task check: fast + sample.
Left: OI-030, OI-024, OI-123, OI-164 (b), UI-024, OI-136, OI-138, OI-251, OI-252.

## 13.298 UX13.5 order-dependent tests, sweep tools, all sweeps and journeys (2026-12-23, iteration 607)
OPEN 63 -> 63 (OI-224 fixed, OI-175 closed by re-check, OI-254 and OI-255 opened); task check: fast.
Daily 94/94, store 92/4/0/0, clean 667/0/0, charts 3241 PASS / 19 GAP / 0 CRASH; details briefs/UX13_5_compare.md.

## 13.299 UX13.6 chapter close-out (2026-12-24, iteration 608)
Full gate failed once (j08 Model view card width), fixed in 677893f9, passed on run 2; frozen app all journeys PASS; .dmg built. OPEN 135 -> 65, net fixed-opened 22 (target 25 missed).

## 13.301 UX14.1 large tables: the last four refusals, answers beside small tables, timing (2026-12-24, iteration 609)

Store sweep 96 SAME, 0 REFUSED, 0 DIFFERS, 0 CRASH; task check fast + sample. OPEN 66 -> 67 (4 fixed, 1 re-check, 6 opened); load of 1,000,000 rows 6.2 s app (target 5 s missed).

## 13.302 UX14.2 charts on the canvas: picks, legends, empty cells, Show as table, marks and lines (2026-12-24, iteration 610)

Chart slice 318 PASS 0 GAP 0 CRASH, store sweep 96 SAME, task check fast. OPEN 67 -> 60 (7 app fixes, 3 test-tool fixes, 3 opened); OI-110 and OI-028 stay open.

## 13.303 UX14.3 tables, cards, slicers, buttons and panes (2026-12-24, iteration 611)
Merged, task check: fast. FIXED 7 (OI-241, OI-240, OI-066, OI-040, OI-164, UI-024, OI-136), OPEN 60 -> 52.
Left: OI-068 (large-table sort list, table More menu), OI-144; OI-273 must be fixed before the UX14.6 gate.

## 13.304 UX14.4 tests, sweep exit, Power Query editor, Model view (2026-12-24, iteration 612)
Merged ux14-4-tests-editor into fix37, task check: fast + sample; FIXED 8, CLOSED by re-check 1, OPEN 52 -> 45.
Still open: the order-dependent tests (OI-097, OI-208, OI-231, OI-274).

## 13.305 UX14.5 sweeps, journeys and timing on the UX14 code (2026-12-24, iteration 613)
Records only: store 96/0/0/0, clean 667/0/0, charts 3253/19/0, journeys 94/94; chapter FIXED 28, OPEN 45.
Next: UX14.6; OI-273 first, before the chapter gate.

## 13.306 UX14.6 chapter close of UX14 (2026-12-24, iteration 614)
Full gate FAILED on 3 light journey pictures (OI-277..279); frozen app journeys 94/94; .dmg built.
OPEN 66 -> 51, target 30 missed (by fixes alone 55); FIXED 28; next: Team-Planner.

## 13.308 UX15.1 audit and checks that did not check (2026-12-24, iteration 615)
Merged, task check fast: OPEN 51 -> 40 (FIXED 15, test/tool; opened 4; app fixes 0). Audit in briefs/UX15_1_audit.md; load-time change was the timer; app defect OI-288 open.

## 13.309 UX15.2 large tables: refusals, Top N, yes/no words (2026-12-24, iteration 616)
Merged, task check fast + sample: OPEN 40 -> 35 (FIXED 4, re-check 2, opened 1; net 3, target missed). Store sweep 104/0/0/0.
Left: OI-192, OI-266 (SQL ranking), OI-264 (blank yes/no), OI-216/217 and 1,000,000-row seconds not measured (foreign job).

## 13.310 UX15.3 report canvas: picks, exports, sort, tooltip pages (2026-12-24, iteration 617)
Merged, task check fast: OPEN 35 -> 27 (FIXED 9, of which 1 test tool; re-check 1; opened 2; net 7). Store sweep 104/0/0/0.
Left: OI-280 (small multiples labels), OI-092 (related-axis drill and date grouping), OI-293, OI-294.

## 13.311 UX15.4 order rows, Model view, column ribbon, distinct count (2026-12-24, iteration 618)
Merged, task check fast + sample: OPEN 27 -> 22 (FIXED 7; re-check 1; opened 3; net 4). Store sweep 104/0/0/0.
Left: OI-097, OI-208, OI-231, OI-274 (order), OI-296, OI-297, OI-298.

## 13.312 UX15.5 sweeps, journeys and timing on the UX15 code (2026-12-24, iteration 619)
Records only, no code change: store 104/0/0/0, clean 667/0/0, charts 3252 PASS / 19 GAP / 0 CRASH, journeys all PASS (100 of 100), 1m load 6.3 s (A/B: same as UX14.4 code). OPEN 22 -> 25 (OI-234 put back; OI-300, OI-301 opened, OI-302 LATER); chapter FIXED 34, opened 12, net 22.
Left: OI-216 load target, OI-300, OI-301; UX15.6 runs the full gate.

## 13.313 UX15.6 chapter close-out (2026-12-24, iteration 620)
Full gate PASSED (118,822 passed, 831,798 answers, 0 DIFF); source and packaged journeys core-N 94/94, F01-F06 6/6; .dmg built.
OPEN 51 -> 28 over UX15 (target 20 missed; 34 fixed, 4 closed by re-check, 15 opened). Back to Team-Planner.

## 13.315 UX16.1 hunt and canvas text box (2026-12-24, iteration 621)
OI-288 fixed (4512b531), task check: fast. Hunt: 22 findings, 5 rows OI-305..309, 4 NEEDS OI-310..313; review leftover OI-314 (data loss).
OPEN 28 -> 33. Power Query and typing hunt areas only partly driven.

## 13.316 UX16.2 wrong DAX values and large-table engine values (2026-12-25, iteration 622)
OI-296, OI-297, OI-290 fixed (33a1d887), known wrong values 70 -> 41, task check: fast + sample (full replay, 0 DIFF, 0 CRASH).
OPEN 33 -> 31; OI-316 opened; OI-031, OI-192, OI-264 stay open with shorter text.

## 13.317 UX16.3 data side: dates, Trim M, relationship Add, refresh message (2026-12-25, iteration 623)
OI-305..309 fixed, merged 963d58d8, task check: fast + sample.
OPEN 31 -> 27; OI-318 opened; OI-216, OI-217 not attempted; OI-317 NEEDS-PBI-CHECK.

## 13.318 UX16.4 canvas and UI (2026-12-25, iteration 624)
Merged 92dcfbfd, task check: fast. OPEN 27 -> 18 (FIXED 8, OPENED 1); OI-097 leak found by halving.
Left: OI-293 (Legend / large tables), OI-274, OI-320.

## 13.319 UX16.5 all sweeps (2026-12-25, iteration 625)
No app change, task check: fast. No regression, CRASH 0, store 104 SAME, chart rows unchanged. OPEN 18 -> 20 (OI-322, OI-323); chapter FIXED 17, OPENED 11.


## 13.320 UX16.6 chapter close-out (2026-12-25, iteration 626)
Full gate run 1 FAILED on one test (a home path in a docstring), fixed bfeb1631, run 2 PASSED; source and frozen journeys all pass, .dmg built. OPEN 20 -> 25 (S0 28, target 12 missed), chapter FIXED 17, opened 16, net 1.

## 13.322 UX17.1 Power Query hunt (2026-12-25, iteration 627)
Driven 272 of 293; no app code merged, OI-329 to OI-338 opened (OPEN 25 -> 32). Tool left on ux17-1-pq (review NOT PASS, 3 h stop); no Power BI answers (VM suspended). Task check: fast.

## 13.323 UX17.2 chart and report hunt (2026-12-25, iteration 628)
Driven 285 of 435; tools/chart_option_hunt.py merged; OI-339 to OI-341 fixed, OI-342 to OI-359 opened (OPEN 32 -> 43). Task check: fast.

## 13.324 UX17.3 wrong DAX values and large-table engine, not merged (2026-12-25, iteration 629)
OI-323 and OI-320 are on branch ux17-3-dax (review PASS, replay 0 DIFF / 0 CRASH; task check incomplete at the 3 h stop); OI-316 / OI-264 reverted.
OPEN 43 -> 46 (OI-360, 361, 362 opened); FIXED 0; new ALLSELECTED battery not answered (VM suspended).

## 13.324b UX18.1 Power BI answers for Power Query (2026-12-25, track B)

148 commands: 133 same, 3 differ, 12 not asked. Fixed OI-327, OI-370; OI-322 partly. OPEN 51 after sync with track A at 8f26ff80; task check: fast + sample.

## 13.325b UX18.2 Power Query fixes (2026-12-25, track B)

FIXED OI-371, 372, 373, 334; OI-333 partly; OI-293 reverted; OPEN 51 -> 48. Task check: fast + sample. 50,000-row pass not measured, moved to UX18.5.

## 13.325 UX17.4 cause groups and order leaks (2026-12-25, iteration 630)

FIXED 8, OPEN 48 -> 46 after sync with track B at c6edee4e; OI-330 taken out (store engine differs). Task check: fast + sample.

## 13.326b UX18.B3 DAX engine and large-table rows (2026-12-25, track B)
Fixed OI-316, OI-264, OI-320, OI-323; OI-031 open (60 new Power BI answers saved, no derived rule); new OI-390. Task check: fast + full replay. OPEN 46 -> 43.

## 13.326 UX17.5 sweeps and hunt slices (2026-12-25, iteration 631)
All sweeps and both hunts run on UX17 code; hunt slice tests merged; CRASH 0; OI-391 and OI-392 opened.
Compare and review: briefs/UX17_5_compare.md, briefs/UX17_5_review.log.

## 13.327b UX18.3 chart numbers and look (2026-12-26, track B)
Fixed OI-380, 325, 326, 349, 345, 347, 348, 350, 344; 576 shown values equal plain Python; 47 unread cells settled. OPEN 44 -> 38. Task check: fast + sample.

## 13.328b UX18.B4 OI-031 two DAX rules (2026-12-26, track B)
ALLSELECTED is rebuilt from outer filters, group keys, loops and the CALCULATE log; a loop beside a cleared group key walks without that key. Known wrong values 45 -> 3. Task check: fast + full replay.

## 13.327 UX17.6 chapter close-out (2026-12-26, iteration 632)
Gate 1 FAILED (29 test/tool failures), one fix round, gate 2 PASSED; .dmg and packaged-app journeys green; OPEN 37 after sync with track B, target 10 missed. Task check: full gate (second run).

## 13.329b UX18.B5 rank 2 rows (2026-12-26, track B)
FIXED OI-390 (COUNTA), OI-330 (slash dates); OI-374 / OI-375 narrowed; new OI-400. Task check: fast + full replay (DIFF 0), store sweep 0 differs, clean sweep 667/0/0, daily 21/21, j01-j08 246/246.

## 13.329 UX18.4 tests that fail only beside others (2026-12-26, iteration 633)
Strict leak check by default, offenders fixed, leak_known.txt empty; recording run 119,354 passed / 3 failed; planted break 4 of 4.
Task check: fast. Strict whole-suite run left to the UX18.6 gate. OPEN 37 -> 37.

## 13.330b UX19.B1 Power Query rows left open (2026-12-26, track B)
FIXED OI-398, OI-333, OI-377, OI-382; new OPEN OI-403, OI-404, OI-406; NEEDS OI-405; OPEN 37 -> 36.
Task check: fast + sample (clean sweep 667/0/0, daily 21/21); Thinker PASS; merge f2ceebfa.

## 13.331b UX19.B2 parked rows sorted, Power BI asked (2026-12-26, track B)
OPEN 36 -> 43 (OI-036, 009, 317, 392, 405, 407, 408), no app code; 2 closed by re-check, 1 duplicate; task check: fast.
Rows for the fix task: briefs/UX19_B4_rows.md.

## 13.331 UX19.A1 no test hangs (2026-12-26, iteration 634)
Per-test time limit, gate re-run with a limit (OI-399), test files free what they built, Fusion style set only when needed; task check fast.
Left: peak worker 7.29 GB (OI-410), 9 order-dependent teardown errors (OI-409), item 5 rows not started.

## 13.332b UX19.B3 chart and pane rows (2026-12-26, track B)
FIXED OI-396, 391, 395, 351, 381; OI-383 closed by re-check; OPEN 45 -> 43; task check: fast.
Left: OI-280, 303, 324, 335 and new OI-411, 412, 413, 415; OI-414 needs a Power BI answer.

## 13.332 UX19.A2 DAX asker and refused values (2026-12-26, iteration 635)
asker merged; rule R merged (gap-reject 34,615 -> 33,203, DIFF 0); rule T out (OI-416); OPEN 43 -> 47; task check: fast + full replay.
The brief's 300-value sample was not run: Power BI's answers to the refused values are already saved; the reasons are in briefs/UX19_refusal_reasons.txt.

## 13.333b UX19.B4 what Power BI answered differently (2026-12-26, iteration 636)
OI-392, OI-405, OI-408 fixed; parts of OI-407, 036, 317, 406 (large tables need track A); OI-404 reverted; OPEN 47 -> 44.
Task check: fast + sample.

## 13.333 UX19.A3 large tables (2026-12-26, iteration 636)
Merged: OI-362, OI-361, load-step printout (OI-216), slow-test line (OI-419); OI-360 and OI-293 reverted to branch ux19-a3-rows-293-360.
Task check: fast + full replay; OPEN 44 -> 47; details in HANDOFF.md.

## 13.334b UX19.B5t whole suite before the chapter gate (2026-12-26, iteration 637)
Theme guard, bare QGuiApplication, old-engine check and R059 expectation repaired; whole suite 119,480 passed, 1 failed (R059, fixed, file re-run), 0 errors.
OPEN 47 -> 44; new OI-426 (track A). Task check: fast + whole suite.

## 13.335b UX19.B6 five rows (2026-12-26, iteration 638)
Merged: OI-426, OI-407 (large), OI-425; OI-036 and OI-009 stay open.
OPEN 44 -> 43; new OI-427, OI-428, NEEDS OI-429. Task check: fast + sample (guard 126 passed; 256 test files 12,004 passed, 4 skipped, 9 xfailed; parity --sample 20 PASSED, 3,167 answers DIFF 0 CRASH 0, VAT and DSI workbook answers not run in track B).

## 13.334 UX19.A4 sweeps and journeys (2026-12-26, iteration 637)
Task check: fast (222 passed). All sweeps run, timings not alone, OPEN 43 -> 48 (OI-430..434); compare in briefs/UX19_A4_compare.md.

## 13.335 UX19.A5 chapter close of UX18 and UX19 (2026-12-26, iteration 638)
Full gate PASSED (one run, 92 min); source 290 steps and frozen core-N 94/94 pass; .dmg built. OPEN 53: targets 15 (UX18) and 10 (UX19) both missed; Team-Planner is called back.

## 13.337 UX20.A1 sort of the UX19.A4 sweep findings (2026-12-26, iteration 639)
94 findings: KNOWN ROW 20, NEW 3 in 2 causes (OI-440, OI-441), NOT A DEFECT 47, NEEDS 24 (OI-442). No code.
OPEN 53 -> 55; list in briefs/UX20_A1_sorted.md; task check none, answer pack test 11 passed.

## 13.338 UX20.A2 rank 2 rows (2026-12-26, iteration 640)
FIXED OI-427, OI-421, OI-293; OI-417 struck (VM off). Opened OI-443, OI-444, OI-445. OPEN 55 -> 55, net rule missed.
Task check: fast + sample (13,639 tests, store sweep 104 SAME, sample DIFF 0, five journeys PASS).

## 13.339b UX20.B1 Power Query rows (2026-12-26, iteration 641)
FIXED OI-400; OI-317 partly; OI-432 tool only; OI-403 reverted; OI-375 not coded. Opened OI-446, OI-447.
Task check: fast + sample.

## 13.339 UX20.A3 timings alone, load step (2026-12-26, iteration 642)
FIXED OI-216, OI-217 (column profile kept per table version). OI-234 reverted, OI-328 not reproduced. Opened OI-448. OPEN 56 -> 55.
Task check: fast + sample.

## 13.340b UX20.B2 chart rows (2026-12-26, iteration 643)
FIXED OI-411, OI-412, OI-303; OI-433 labels only; OI-280 reverted; opened OI-449, OI-450. OPEN 55 -> 54.
Task check: fast. Chart sweep slice PASS 748, GAP 5, CRASH 0.

## 13.340 UX20.A4 large tables answer as small ones do (2026-12-26, iteration 644)
FIXED OI-360, OI-424, OI-423, OI-418 (test tool); OI-422 reverted, stays OPEN; opened OI-451, OI-452, OI-454; NEEDS OI-453. OPEN 54 -> 53.
Task check: fast + sample. Store sweep SAME 104, DIFFERS 0, CRASH 0.

## 13.341b UX20.B3 import count, messages, pane names, hunt tools (2026-12-26, iteration 645b)

OI-428, OI-431, OI-324 fixed in the app and OI-335 in the hunt tool; OI-434 partly (stays open). Opened OI-455 and OI-466 to OI-469 (first written as 451-454, which UX20.A4 used); task check fast + sample.

## 13.341 UX20.A5 chapter close (2026-12-26, iteration 645)

Full gate PASSED (1 run, 70 min); source journeys 290 steps PASS; frozen daily 92/92; .dmg built; store sweep SAME 104, DIFFERS 0, CRASH 0; clean sweep PASS 667, GAP 0, CRASH 0.
OPEN 54 (S0 53, target 30 missed); rows FIXED 17, opened 18; UX20.B4 parked on its branch.

OI-428, OI-431, OI-324 fixed in the app and OI-335 in the hunt tool; OI-434 partly (stays open). Opened OI-451 to OI-455; task check fast + sample.

## 13.342b UX20.B4 five tests that failed once beside others (2026-12-26, iteration 646b)
Four rows fixed (one app, three test tool), OI-397 left for a crash in controller.py, OI-460 to OI-462 opened; task check: fast.
Parked on branch ux20-b4-flaky because of the track A close-out merge stop; the next chapter merges it.

## 13.343b UX21.B1 mixed Custom Column (2026-12-26, iteration 647b)
OI-009 built on branch ux21-b1-any (0c3a1c60), not merged: review 2 NOT PASS (text replay at Close & Apply gets no parameters or initial types).
Rows fixed 0; OI-500 (NEEDS) and OI-501 opened; UX20.B4 merged and pushed (313d4e8f).

## 13.343 UX21.A1 blanks and date axes on large tables (2026-12-26, iteration 646)

FIXED OI-451, OI-443, OI-452; CLOSED by re-check OI-436; OI-092 date part fixed; opened OI-470 (rank 2), OI-471 (rank 5). OPEN 54 -> 52.
Task check: fast + sample.

## 13.344b UX21.B2 date text (2026-12-26, iteration 648b)
OI-448 fixed (df8dc732), OI-406 DECIDED-KEEP, OI-374 1.4999 closed by re-check (row open), OI-375 parked: needs controller.py (track A). Task check: fast.

## 13.345b UX21.B3 test time and journey judging (2026-12-27, iteration 649b)
OI-435 and OI-234 FIXED (test-tool fixes); OI-455 open; new OI-503 to OI-506.
Task check: fast. Gate minutes are measured in UX21.A5.

## 13.344 UX21.A2 other rank 2 rows of the controller and the store (2026-12-27, iteration 647)

FIXED OI-470, OI-444, OI-036; OI-138 and OI-466 partly; opened OI-472..OI-475. OPEN 53 -> 54. Task check: fast + sample.

## 13.346b UX21.B4 chart text (2026-12-27, iteration 650b)
OI-449, OI-440, OI-437 FIXED (app); OI-433 FIXED (test-tool); new OI-507 to OI-511.
Task check: fast.

## 13.347b UX21.B5 text commands and shape titles (2026-12-27, iteration 651b)
New shapes take a title not in use (5d640693); OI-317 had no command left to change in track B files.
OI-317 and OI-466 stay OPEN with their blockers; task check: fast + sample.

## 13.345 UX21.A3 DAX loop value, picks, Change type (2026-12-27, iteration 648)
OI-472, OI-473, OI-422, OI-447 FIXED (app); OI-031 COUNTX part fixed; OI-474, OI-446 open; new OI-476.
Task check: fast + sample.

## 13.346 UX21.A4 Power Query speed on 50,000 rows (2026-12-27, iteration 649)
OI-430 FIXED (app): one replay and one profile per command; step limit 2,000,000 cells. Sort 13.63 -> 3.97 s. New OI-477, OI-478.
Task check: fast + sample.

## 13.347 UX21.A5 chapter close of UX21 (2026-12-27, iteration 650)
Full gate PASSED, first run, 33 min; frozen core-N 94/94; .dmg built. OPEN 54 -> 53; rank 1-2 not blocked 12 -> 8 (target 0 missed).
No app code change.

## 13.349b UX22.B1 DAX loop and the waiting rows (2026-12-27, iteration 652b)
OI-031 loop part closed by re-check (pin test 7bc44cf0, no app code); OI-031 stays OPEN for the FORMAT sixth decimal. OI-374, OI-512, OI-513 wait for Power BI (briefs/UX22_pbi_questions.md); OI-514 opened. Task check: fast + sample.

## 13.350b UX22.B2 SUMX / AVERAGEX speed (2026-12-27, iteration 653b)
OI-503 FIXED (app, 75c8cfd5): types walked once per loop; 100,000 rows SUMX and AVERAGEX 4.44 -> 1.89 CPU s. New OI-515 (rank 5).
Task check: fast + sample.

## 13.351b UX22.B3 Append and Merge limits, three unsafe tests (2026-12-27, iteration 654b)
OI-477, OI-461, OI-462 FIXED; OI-460 CLOSED by re-check; OI-516, OI-517 opened (rank 5). OPEN 53 -> 51. Task check: fast.

## 13.349 UX22.A1 (Blank) and hidden picks (2026-12-27, iteration 652)
Not merged: branch ux22-a1-family, review NOT PASS on one label line after the one fix round; OI-476 stays OPEN. New OI-480 (rank 2), OI-481 (rank 5).

## 13.352b UX22.A2 mixed Custom Column, not merged (2026-12-27, iteration 655b)
OI-009 stays OPEN on branch ux22-a2-any (b49b3881): review 2 NOT PASS (Replace Values guard refuses every Any column). Next: decide keep as text. OI-518 opened (rank 3). OPEN 53 -> 54. No app code merged.

## 13.353b UX22.B5 mixed Custom Column keeps its numbers, merged (2026-12-27, iteration 656b)
OI-009 FIXED c508f10f; review PASS, task check: fast + sample. OI-519 (NEEDS-PBI-CHECK) opened; OI-518 reproduces and stays OPEN. OPEN 54 -> 53.

## 13.350 UX22.A3 failed conversions kept apart from empty cells (2026-12-27, iteration 653)
OI-474 FIXED (373e6015, ca543589): hidden BOOLEAN `__failed:<column>`, visible cell stays NULL, format 101 with `failed_marks`. Narrows 13.11 option B: some filters and Remove duplicates now refuse in words (OI-482, OI-483, OI-484). Task check: fast + sample.

## 13.354b UX22.B6 (Blank) picks and every axis field in drill through, merged (2026-12-27, iteration 657b)
OI-476 and OI-480 fixed: one function turns picked labels into per-field filters for drill through, tooltip and carried picks. Synced with track A at e75cc43a (UX22.A3). Task check: fast + sample (2612 passed, store sweep SAME 104 DIFFERS 0 CRASH 0, sample PASSED). Journeys F02 F03 F05 D57 D68 D87 in dark and light: 12 runs, 10 pass in the grouped run; F02 passes alone (fails in a 2-job run on fix37 too, OI-526). OPEN 56 -> 60.

## 13.351 UX22.A4 equal titles and the Trim sentence, merged (2026-12-27, iteration 654)
OI-466 and OI-317 fixed (task check: fast). OI-138 not merged (branch ux22-a4-drill, one point left); OI-486 LATER, OI-487 opened.

## 13.352 UX22.A5 chapter close (2026-12-27, iteration 655)
Full gate PASSED run 1 (43 min), .dmg built, frozen journeys all pass. OPEN 53 -> 61, rank 1-2 fixable 5: both chapter targets missed; OI-520 fix parked on ux22-b7-cross.

## 13.355b UX22.B7 page cross-filter by every axis field, parked on branch (2026-12-27, iteration 658b)
OI-520 fixed on ux22-b7-cross (7829820f, d874d36d): cross-filter, highlight and the click check use the drill-through per-field filters; unreadable or crossed picks are refused in words.
Task check: fast + sample passed. Not merged or pushed (track A chapter close-out running).

## 13.356b UX23.B1 part 1: OI-520 merged (2026-12-27, track B)
Parked branch ux22-b7-cross rebased on b02da743, task check: fast, store sweep 104 SAME. OI-518 follows on ux23-b1-preview.

## 13.354 UX23.A1 synced slicers in drill through and Back, merged (2026-12-27, iteration 656)
OI-138 and OI-487 fixed (helper _can_sync; _slicer_labels reads the series, else the store list under the slicer's filter context); OI-031 moved to NEEDS-PBI-CHECK with a pack entry.
Task check: fast. New rows OI-540 (rank 2) to OI-545.
OI-518 fixed (task check: fast + sample), 3 coder rounds, review 3 PASS. Opened OI-560, OI-561.

## 13.357b UX23.B2 family table, clicked point (2026-12-27)
OI-522, OI-523, OI-524 fixed, OI-521 DECIDED-KEEP; 174 cases: 141 PASS, 0 FAIL, 33 not drawable.
Task check: fast + sample. New rows OI-562 to OI-564, NEEDS-PBI-CHECK OI-565, OI-566.

## 13.357 UX23.A2 slicer family table and Between bounds (2026-12-27, iteration 659)
180-case table of slicers, sync, drill through, Back and bookmarks passes; a Between range is its two bounds up to 2,000 different values.
Merged; OI-540 stays open above that size, OI-546 opened (unsynced pick lost on page change). Task check: fast.

## 13.358 UX23.A3 large tables: groups ranked and cut in the store (2026-12-27, iteration 660)
Top N (whole-number order) and unsorted Tables no longer read every group into Python; 600,000 values: 33 and 104 rows.
Merged; OI-266 and OI-182 fixed, OI-547 opened for the shapes still not cut. Task check: fast + sample.

## 13.359b UX23.B3 number-type tests answered by the taken branch (2026-12-27, track B)
OI-416 FIXED; 7,373 saved answers won, different 0, crashed 0; third round used; task check: fast + sample.
New NEEDS-PBI-CHECK OI-567: parts of a conditional that are not taken.

## 13.360b UX23.B4 Change type to Date/Time: hour 24 and eight digits (2026-12-27, track B)
OI-375 split: this part FIXED for new imports, rest OI-569 DECIDED-KEEP; task check: fast + sample.
New OI-568 (rank 2): auto-typed Date/Time still reads hour 24 as the next day.

## 13.361b UX23.B5 auto-type against Change type (2026-12-27, track B)
OI-568 stays OPEN (needs controller.py `_commit_import`); family table merged as strict xfails (a7efd41d), no app change.
Task check: fast. New OI-570 (rank 4).

## 13.359 UX23.A4 slicer picks across pages, Between bounds, small rows (2026-12-27, iteration 661)
OI-546, 454, 514, 526 fixed; OI-540 narrowed, still OPEN; OI-508 needs ChartCard.qml; 482/484/404 decided-keep, 507 closed, 483 NEEDS-PBI-CHECK, 403 LATER.
Task check: fast. New OI-548 to OI-553 (four of rank 2).

## 13.360 UX23.A5 chapter close: full gate PASSED, new .dmg (2026-12-27, iteration 662)
Gate 47 min, 121,311 passed, 831,858 answers with DIFF 0; frozen core-N 94/94; family tables 180/180 and 141/174 (33 not drawable).
OPEN 61 -> 61, rank 4 20 -> 12; target 'rank 1-3 with a fixable part = 0' missed with 8 rows (see OPEN_ITEMS.md).
## 13.362b UX23.B6 one converter for auto-type (2026-12-27, track B)
PARKED on branch ux23-b6-autotype (merge stop); OI-568 stays OPEN for the Power Query Close and Apply path.
Task check: fast + sample.

## 13.363b UX24.B1 picks and drill (2026-12-27, track B)
OI-527, OI-568 fixed; OI-528 only part (a); OI-529(a) taken back (test failed alone). New OI-600 to OI-603. Task check: fast; store sweep 104 SAME; journeys 20/20.

## 13.362 UX24.A1 last slicer rows (2026-12-27, iteration 663)
Slicer picks follow their page on every page change; a Between range is its two bounds (OI-541, 542, 543, 548, 549, 550, 553 fixed). Task check: fast; left: OI-540 (one type case), OI-580 to OI-585.

## 13.363 UX24.A2 family table, chart options (2026-12-27, iteration 664)
166 cases: 157 pass, 9 strict xfail (OI-587 to OI-589); visual Top N works on six more chart types. Task check: fast.

## 13.364b UX24.B2 cleaning by column type (2026-12-27, track B)
Table 178 cases: PASS 112, FAIL 5 (OI-605, 606, 608), CANNOT-ASK 61 (OI-610); one app change (true/false to number). Imported typed columns keep text cells: OI-604, 607, 608, 609 open. Task check: fast + sample.

## 13.365b UX24.B3 bookmark drill state, editor types, words (2026-12-27, track B)
FIXED OI-600, 561, 478, 446; OI-404 words. OI-488 open (needs transformations.py), OI-560 open. Task check: fast + sample.

## 13.364 UX24.A3 Between slicer as two bounds, Highlight on large tables (2026-12-27, iteration 665)
Fixed OI-581, 582, 580, 563, 508, 509; OI-540 and OI-562 narrowed; new OI-591. Task check: fast + sample.

## 13.366b UX24.B4 imported typed cells, late rank 5 words and look (2026-12-27, track B)
FIXED OI-564, 439, 467; OI-475 closed by re-check; OI-604/608/609 fixed on the editor path only, still open. OI-615 opened. Task check: fast.

## 13.367b UX24.B5 audit of expectation changes (2026-12-27, track B)
Read-only, 75 of 75 changes of UX21 to UX24: RIGHT 66, DOUBT 7, WRONG 2; report briefs/UX24_expectation_audit.md.
Opened OI-616 (rank 2), OI-617 to OI-619 (rank 5); no code or test changed. OPEN 61 -> 65.

## 13.365 UX24.A4 late serious rows, large groups cut in the store (2026-12-27, iteration 666)
FIXED OI-587, 589, 591; OI-547 narrowed; OI-588 and 540 left (need functions outside the list). New OI-592 to 594 (rank 2), OI-595.
Task check: fast + sample. OPEN 65 -> 65.

## 13.366 UX24.A5 chapter close: open items after UX24 (2026-12-28, iteration 667)
Full gate run 1 FAILED (fixture path, 132b0539), run 2 PASSED, 35 min. .dmg built; journeys on the frozen app all PASS; store sweep 104 SAME, cleaning 667/0/0, charts 2082 PASS, 1 GAP (test script, OI-596).
OPEN 61 -> 66 (rank 2: 15, rank 3: 0, rank 4: 15, rank 5: 36). Parked: ux24-b6-cleandialogs. REPLAN.

## 13.368b UX24.B6 Replace Values on imported typed columns (2026-12-27, track B, PARKED on ux24-b6-cleandialogs)
FIXED on the branch OI-605, OI-607; OI-606 open (transformations.py). OI-620 to OI-625 opened. Task check: fast + sample.

## 13.369b UX25.B1 typed cells for new imports, one reader (2026-12-28, track B, iteration 668)
FIXED OI-606, OI-609; OI-604, 608, 615 narrowed. New OI-640 to 643. Task check: fast + sample.
Left: reference/append/merge option; merge key value/text (OI-640, rank 1).

## 13.368 UX25.A1 large tables read typed cells as values (2026-12-28, track A, iteration 668)
FIXED OI-608, OI-615; OI-611 narrowed. New OI-626 (NEEDS-PBI-CHECK). Task check: fast + sample.
One reader `pq_plan.cell_sql`; `plan_step(types=None)` keeps the old SQL.

## 13.370b UX25.B2 new steps on tables imported before (2026-12-28, track B, iteration 669)
mark_new_steps marks every new or edited step ("cells": "power_bi"); Sort and duplicate steps over failed cells are refused when added or edited (in memory); query types follow Unpivot. Task check: fast + sample; FIXED OI-604, OI-612.

## 13.371b UX25.B3 cleaning cases nobody could judge (2026-12-28, track B, iteration 669)
Test-only merge: CANNOT-ASK 29 -> 27 of 178 (target 20 missed: unpivot 9 has no saved typed answer, split 9 and merge 8 have no M from the app, 1 large).
OI-640 built and reverted: Apply needs controller._commit_transform_session to pass the session column types; OI-640 is the first row of the next task that may change it.

## 13.369 UX25.A2 large Replace Values and the refusals left in the cleaning table (2026-12-28, track A, iteration 669)
FIXED OI-611, OI-616, OI-627; new OI-628 to OI-632. Task check: fast + sample.
Replace compares values of the column's type in store/pq_plan.py; failed cells never match; Sort and Remove Duplicates over failed cells are refused.

## 13.372b UX25.B4 Append limit, typed combine inputs, hierarchy picks (2026-12-28, iteration 670)
FIXED OI-640, OI-641, OI-488, OI-529, OI-528; new OI-644 to OI-649, OI-602 reopened. Task check: fast + sample.
One query-result limit (file_import.MAX_QUERY_ROWS = 200,000) apart from the import limit of 100,000.

## 13.370 UX25.A3 ranges on every number type, totals follow Top N (2026-12-28, iteration 670)
FIXED OI-592, OI-593, OI-594, OI-540; new OI-633 to OI-638. Task check: fast.
Between bounds on fixed decimal and percentage columns are marked and compared as numbers; other filter readers are unchanged.

## 13.373b UX25.B5 Merge keys that cannot be compared (2026-12-28, iteration 671)
A typed-key family (118 cases) confirms OI-640; a pair that cannot match is now refused in words, except anti and full outer joins and null keys on both sides.
Left: OI-650 to OI-655. Task check: fast + sample.

## 13.374b UX25.B6 Editor Sort on large appended queries (2026-12-28, iteration 672)
Faster row copy, column typing and table compare; OI-644 FIXED (100,000 rows 23.6 -> 9.2 s), no result changed.
Left: OI-656 (200,000 rows over 15 s for Remove Duplicates), OI-657. Task check: fast + sample.

## 13.371 UX25.A4 chart option table all PASS, Highlight on large maps, audit and review rows (2026-12-28, iteration 671)

FIXED OI-588, OI-562, OI-583, OI-633, OI-634, OI-617, OI-632; CLOSED by re-check OI-635; opened OI-639, OI-662, OI-663. Chart option table 178 of 178 PASS; task check: fast + sample.

## 13.375b UX25.B7 Merge keys with nulls warn (2026-12-28, iteration 673)
OI-651 FIXED (a warning, rows unchanged). OI-650 open: needs controller.merge_queries_dialog, parked on ux25-b7-oi650-parked.
Opened OI-660, OI-661 (rank 4). Task check: fast + sample.

## 13.372 UX25.A5 chapter close (2026-12-28, iteration 672)
Gate run 1: 8 failed; one fix round; run 2 PASSED (122,938 tests, DIFF 0). OPEN 66 -> 79; rank 1-3 fixable 8 (target 0 missed).
.dmg from 1f1335da; frozen journeys 94/94; parked B7-B10 branches named in HANDOFF.
## 13.376b UX25.B8 OI-650 merge key of an old import (2026-12-28, iteration 674)
PARKED on branch ux25-b8-oldimportkey (merge stop: UX25.A5 started). Task check: fast + sample; OI-650 fixed on the branch, opened OI-665, OI-666.

## 13.377b UX25.B9 OI-665 script Change Type on an old import merge key (2026-12-28, iteration 675)
PARKED on branch ux25-b9-scriptkey (merge stop: UX25.A5). Task check: fast + sample; OI-665 fixed for CSV on the branch, opened OI-667 (Excel/JSON text key).

## 13.378b UX25.B10 OI-667 every caller of the query evaluation gets the pre-step rows (2026-12-28, iteration 676)
_query_candidate looks up the pre-step rows; "made by a step" is read from them for every file kind (bfd5e3e5, 630b6038, a4ab01c9). Parked on ux25-b10-allcallers (merge stop); task check: fast + sample; OI-668 to OI-670 opened.

## 13.374 UX26.A1 whole path: step, chart, save, open, Refresh (2026-12-28, iteration 677)

Tests only: 36 paths x 3 stages, 84 PASS, 10 FAIL, 14 CANNOT-ASK; no rank 1-3 cause. Rows OI-676 to OI-679; task check fast + sample.

## 13.374b UX26.B1 whole path: import, step, Close & Apply, model (2026-12-28, iteration 678)
XML records with different fields load (OI-676 FIXED). Path table B 107 PASS / 13 FAIL of 120 (preview only: OI-681, OI-682, rank 2). Task check: fast + sample.

## 13.375 UX26.A2 totals and leftovers (2026-12-28, iteration 679)
OI-639, OI-662, OI-674 FIXED; opened OI-700 (rank 3), OI-701, OI-702 (rank 4). Task check: fast + sample.

## 13.376 UX26.A3 rank 4 picks and large Change Type (2026-12-28, iteration 680)
Fixed OI-601, 602, 631, 629; OI-585, 551, 628 stay open (need files or functions outside the list). Task check: fast + sample.
OPEN 88 -> 85; store sweep SAME 104, DIFFERS 0, CRASH 0.

## 13.375b UX26.B2 cleaning, import and query leftovers (2026-12-28, iteration 680)

Fixed OI-668, OI-671, OI-682, OI-683; OI-673 and OI-681 stay open (each fix tried and taken back). Task check: fast + sample.

## 13.377 UX26.A4 path leftovers and sorted large tables (2026-12-28, iteration 681)
Fixed OI-677, OI-679, OI-700, OI-705; OI-547 text sort cut in the store (part); OI-678 NEEDS-PBI-CHECK. Task check: fast + sample.

## 13.378 UX26.A5 chapter close (2026-12-28, iteration 682)
Full gate run 2 PASSED (50 min; run 1 failed on one test-file path). OPEN 85 (S0 81); targets for rank 1-3, rank 4, whole-path FAIL and gate minutes missed.
UX26.B3 and B4 parked (merge stop). New .dmg; check list UX26_USER_CHECKLIST.md.
## 13.379b UX26.B3 cleaning command speed (2026-12-28, iteration 682)

OI-656 fixed on branch ux26-b3-editorspeed (PARKED, merge stop); new OI-688, OI-689; merge it at the next chapter. Task check: fast + sample.
## 13.378b UX26.B4 rank 4: Replace Values, row limits (2026-12-28, iteration 682)
Fixed OI-621, 622, 623, 646, 685 on parked branch ux26-b4-rank4clean; OI-649 and OI-624 closed by re-check; OI-570, 645, 673, 681 open; new OI-690, 691. Task check: fast + sample.

## 13.380 UX27.A1 filters (2026-12-28, iteration 683)

Fixed OI-551, OI-585; OI-547 refusal fixed (memory part open); OI-706 open (group clears on large tables); new OI-711.
Task check: fast + sample. OPEN 79 -> 78.
## 13.381b UX27.B1 import and Merge / Append known rows (2026-12-28, iteration 684b)
UX26.B3 and B4 merged; OI-681, 691, 673, 708, 669, 652, 660, 661 fixed; new OI-720, OI-721. Task check: fast + sample.

## 13.381 UX27.A2 visuals (2026-12-28, iteration 684)

Fixed OI-707, OI-701; OI-702 NEEDS-PBI-CHECK; new OI-712. Task check: fast. OPEN 78 -> 69 (with track B's fixes).

## 13.382b UX27.B2 Power Query steps and cleaning known rows (2026-12-28, iteration 685b)
Fixed OI-690, 721, 645, 570; OI-654 re-check; OI-432, 322 NEEDS-PBI-CHECK; new OI-722 to 727. Task check: fast + sample.

## 13.382 UX27.A3 large table and model (2026-12-28, iteration 685)
Fixed OI-706, 628, 663, 711, 675; OI-712 closed by re-check; new OI-713 is NEEDS-PBI-CHECK; OI-417 fixed after Power BI answered 13 expressions (third round used); OI-703, 547 open. Task check: fast + sample.

## 13.383b UX27.B3 editor speed and three editor / import rows (2026-12-28, iteration 686b)
OI-722, OI-724 fixed; OI-688 closed by re-check (rank 3 line not reached when run alone) with a speed gain; OI-728 opened (rank 4, 7.0 s at 100,000 rows); OI-723 open (XML has no typed option).
Task check: fast + sample.

## 13.384b UX27.B4 rest of track B (2026-12-28, iteration 687b)
OI-723 fixed; OI-728 open (6.1 s at 100,000 rows); OI-729 opened (rank 5). Task check: fast + sample.

## 13.383 UX27.A4 large-table rows left in track A (2026-12-28, iteration 686)
Merged: OI-703, OI-725 FIXED; OI-547 text sort cut in the store by the casefold order (rest OPEN); new OI-714 (rank 4).
Task check: fast + sample. Coder Sonnet fixer, review PASS.

## 13.384 UX27.A5 chapter close of the fix-only chapter (2026-12-29, iteration 687)
Full gate PASSED (51 min); .dmg built; OPEN 85 -> 71; rank 1-3 target missed (7 rows), parked ux27-b5-pbidiffers.
Documents and records only after the gate; task check: fast (sync).

## 13.385b UX27.B5 rows where the app differs from Power BI (2026-12-28, iteration 688b)
Parked on ux27-b5-pbidiffers: OI-203, OI-567, OI-513, OI-720 fixed; OI-190, OI-512, OI-626, OI-730 open. Task check: fast + sample.

## 13.386 UX28.A1 large table and model (2026-12-29, iteration 688)
Fixed OI-630, OI-552, OI-471, OI-092; parts of OI-714, OI-547, OI-192 (OI-192 now a user question). New OI-717..719. OPEN 65 -> 63.
Review PASS, no MUST. Task check: fast + sample.

## 13.387b UX28.B1 parked branch merged and its left rows (2026-12-29, iteration 689b)
Parked branch in; OI-730, OI-731 fixed, OI-512 part fixed, part refused; OI-626 reverted; OI-190 NEEDS-PBI-CHECK. Task check: fast + sample.

## 13.387 UX28.A2 visuals and filters rows (2026-12-29, iteration 689)
OI-717, 438, 613, 584, 510, 445 fixed, 441 closed by re-check, 636 NEEDS-PBI-CHECK; OI-280, 450, 715, 719 stay OPEN; new OI-740, 741 (rank 2).
Review 2 PASS. Task check: fast.
## 13.388b UX28.B2 step replay (2026-12-29, iteration 690b)
OI-732 fixed; OI-643, 658, 670, 727 closed by re-check; OI-728, 657, 689 stay open (compare once and type guess per distinct text, not enough for 5 s).
Task check: fast + sample. New NEEDS-PBI-CHECK row OI-734. OPEN 62 -> 57.

## 13.389b UX28.B3 cleaning cells, words, dialogs and import (2026-12-29, iteration 691b)
Fixed OI-729, 625, 686, 718, 726, 653, 614; closed OI-647, 648; OI-560 NEEDS-PBI-CHECK; OI-626 and OI-666 stay OPEN; new OI-735 to OI-738. OPEN 51 -> 45 after sync with track A at 0f3c1030. Task check: fast + sample.

## 13.388 UX28.A3 tests and tools (2026-12-29, iteration 690)
11 test/tool rows FIXED, 6 CLOSED by re-check, OPEN 51 -> 25 after sync with track B at 3e9a4a79; no app code changed; task check: fast.
Left: OI-328, 410, 434, 455, 544, 619, 687; new OI-742.
## 13.390b UX28.B4 rows that wait for Power BI, rest of track B (2026-12-29, iteration 692b)
FIXED OI-737, OI-684; OI-512 and OI-666 wait for a user decision; OI-626, OI-735 handed to track A. briefs/UX28_WINDOW_QUESTIONS.md holds the 100 waiting rows. Task check: fast.

## 13.389 UX28.A4 rest of track A (2026-12-29, iteration 691)
FIXED OI-740, 741, 626, 735; closed OI-733; new OI-743, 744 (rank 2). OPEN 25 -> 22. Task check: fast + sample; 14 tests red on fix37 before and after (OI-736).

## 13.390 UX28.A5 chapter close (2026-12-29, iteration 692)
Full gate 1 red, one fixer round (large Change Type to Decimal wrote another cell than the small table; dialog placeholder contrast), gate 2 PASSED. OPEN 71 -> 25; .dmg, check list and left-for-2027-01-09 list written.

## 13.392 UX29.A1 charts and large-table visuals (2026-12-29, iteration 693)
FIXED OI-744, 747, 748, 450; OI-715 NEEDS-PBI-CHECK; OI-547 narrowed to number-like text sort; OI-749 built then reverted (baseline not named).
OPEN 25 -> 25 (new OI-751 to 755). Task check: fast + sample.

## 13.392b UX29.B1 Change Type: large table = small table (2026-12-29, iteration 693b)
OI-743 and OI-714 fixed: odd number and date/time cells take the small table's own text, joined in the store plan; a column the old code refused converts only if no number would be stored as two texts.
Task check: fast + sample. Left OI-485; new rows OI-760 to OI-767.

## 13.393b UX29.B2 Close & Apply replays a changed query once (2026-12-29, iteration 694b)
OI-689 FIXED (saved steps are replayed only when a later query reads them); OI-728 and OI-657 stay OPEN over 5 s (after-timings taken under load, time again alone). Task check: fast + sample; review PASS; OI-768 opened.

## 13.393 UX29.A2 tests and tools (2026-12-29, iteration 694)
OI-756, 328, 410, 434, 742 FIXED (test tools), OI-455, 544, 687, 738 closed by re-check, OI-619 NEEDS-PBI-CHECK, OI-757 opened; OPEN 30 -> 22.
Task check: fast. A driven app is tied to its driver process (analytics_studio/drive/watch.py).

## 13.394b UX29.B3 rest of track B (2026-12-29, iteration 695b)

OI-764 fixed, OI-760 and OI-763 fixed in part; OI-768 built, review NOT PASS, not merged; OI-762 and OI-752 need track A functions. Task check: fast + sample.

## 13.394 UX29.A3 one measure over two tables, step (a) (2026-12-29, iteration 695)

OI-754 and OI-761 fixed; OI-192 step (a) except KPI merged, row stays OPEN; 6 rows opened. Task check: fast + sample.

## 13.395 UX29.A4 chapter close (2026-12-29, iteration 696)

Audit, full gate (failed, one fix round, passed), sweeps, installer from ca9f59c, check list. OPEN 25 -> 30; rank 1-4 target not met.

## 13.397b UX30.B1 editor and Close & Apply (2026-12-29, iteration 697b)

OI-768 and OI-657 fixed; OI-728 open at 5.18 s (date part), OI-757 in part; OI-800, OI-801 opened. Task check: fast + sample.

## 13.397 UX30.A1 number rule (2026-12-29, iteration 697)

OI-780 merged (d10365a). The number rule stays on ux30-a1-numberrule (ddf5462), one MUST left, for UX30.A2.
Task check: fast + sample.

## 13.398b UX30.B2 two-table measures and chart rows (2026-12-29, iteration 698b)

OI-759, 749, 753, 751, 747, 801 fixed; OI-192 steps KPI/(b)/(c) built and taken out (review 2, two MUSTs; branch ux30-b2-oi192-attempt). OPEN 29 -> 26; task check: fast + sample.

## 13.398 UX30.A2 the step rule and the number rule (2026-12-29, iteration 698)

Merged: OI-758, 781, 782, 762, 769; OI-755 and OI-485 in part; OI-786, OI-787 opened; OI-785, 752, 784, 763, 760 not started. Task check: fast + sample (guard 126; 8,599 tests passed, 0 failed; number forms SAME 5695 / DIFFERS 571 / REFUSED 269; step forms SAME 257/DIFFERS 21/REFUSED 36 to 318/11/33; cleaning table 185/0/32; path table B PASS 140 FAIL 0; store sweep 104 same, DIFFERS 0, CRASH 0; clean sweep PASS 667 GAP 0 CRASH 0; sample 3742 replayed, DIFF 0). OPEN 26 -> 23.

## 13.399 UX30.A3 chapter close (2026-12-30, iteration 699)

Full gate PASSED on run 2 (run 1: 4 failing, test code fixed). Installer from 88bd044; OPEN 30 to 27; OI-767 reopened, OI-788 to 790 opened; rank 1 to 3 and rank 4 targets missed.

## 13.401 UX31.A1 amounts with commas, zero and blank (2026-12-30, iteration 700)
Merged (3a036f9): OI-791 and OI-792 fixed; OI-755 form table DIFFERS 8, REFUSED 399; OI-763 sums say why; OI-793 opened.
Task check: fast + sample. Sort part of OI-763 and the refused conversions go to UX31.A2.

## 13.401b UX31.B1 cards and the blank group (2026-12-30, iteration 700b)

FIXED OI-802, 803, 805, 806, 807; OI-808 parked for Power BI; OI-809 to OI-813 opened; OPEN 28 to 31. Task check: fast + sample; two rounds, Thinker PASS.

## 13.402b UX31.B2 converted text and matrix blank lines (2026-12-30, iteration 701b)
FIXED OI-811, 812, 790, 785, 687, 738, 757; OI-813 re-check; OI-789 NEEDS-PBI-CHECK; OI-788 DECIDED-KEEP; OI-767 and OI-728 stay OPEN; new OI-814.
Task check: fast + sample. Next for OI-767: a new to-text mark, and large SQL returns long plain-digit cells unchanged.

## 13.402 UX31.A2 steps of a large table (2026-12-30, iteration 701)
FIXED OI-786, 760, 766, 784, 787; OI-752 and OI-763 DECIDED-KEEP; OI-755 stays OPEN (part fixed); new OI-794, OI-795. Task check: fast + sample.
OI-785 (track B) and OI-760 met in the convert functions: the plain text of new steps is kept, the two-texts refusal is gone.

## 13.403 UX31.A3 chapter close (2026-12-30, iteration 702)
Full gate passed on run 2 (run 1: one stale refusal pin). Installer from db3825d; store, clean and chart sweeps without DIFFERS, GAP or CRASH.
OPEN 27 -> 20; release NOT READY: OI-755, 767, 789, 794, 814.

## 13.404 UX32.A1 sums and cards (2026-12-30, iteration 703)
OI-755 and OI-814 FIXED, OI-794 CLOSED by re-check; new OI-798 (rank 5), OI-799 (rank 2). Task check: fast + sample. OPEN 20 -> 19.

## 13.405 UX32.A2 text of a new Change Type (2026-12-30, iteration 704)
OI-789 and OI-767 FIXED; new mark `cells: pbi_decimal` on to-text steps, saved steps unchanged. Task check: fast + sample. OPEN 19 -> 17.

## 13.406 UX32.A3 chapter close (2026-12-30, iteration 705)
Gate PASSED on run 2 (run 1: one stale step-record pin, fixed in the test, 4ba15fb). Installer built from 4ba15fb, release 1; release word NOT READY (OI-799, OI-820); OPEN 20 -> 18.

## 13.408 UX33.A1 text column counted, export writes loaded text (2026-12-30, iteration 706)
OI-799 and OI-820 FIXED; OI-821 to OI-826 opened. Task check: fast + sample. OPEN 18 -> 22.

## 13.409 UX33.A2 chapter close of UX33 (2026-12-30, iteration 707)
Full gate PASSED on the second run (test-only fix 0f49bb6); RELEASE 1 = UX33 installer; NOT READY: OI-824, OI-821, OI-822, OI-827. OPEN 18 -> 23. Plan 44.4 item 1 ("the type decides") was replaced by the head note of UX33.A1: a Text column is counted only when a filled cell is not a number.

## 13.411 UX34.A1 one count rule for every visual (2026-12-30, iteration 708)
OI-821, OI-822, OI-825, OI-827 FIXED; OI-828 (rank 1, older) to OI-836 opened. Task check: fast + sample. OPEN 23 -> 28.

## 13.412 UX34.A2 Change Type reads amounts as Power BI does (2026-12-30, iteration 709)
OI-824 FIXED; OI-837 to OI-840 opened. Task check: fast + sample. OPEN 28 -> 31.
Named change beyond 45.4: a saved en-AE step on an import with Power BI number rules now leaves digit texts such as 1_000 or non-ASCII digits empty (saved answers say error), and reads AED 5 as 5; AED 1,200 saved steps without brackets now read; Remove Errors, Replace Errors and filter steps after Change Type can keep other rows.

## 13.413 UX34.A2b a matrix with Minimum, Maximum or Distinct count can be saved (2026-12-30, iteration 710)
OI-828 FIXED; OI-841 to OI-843 opened. Task check: fast + sample. OPEN 31 -> 33.
An installer older than this one cannot open a project that holds min, max or distinctcount; it could never write one. Projects with only sum, count, average are written byte for byte as before.

## 13.414 UX34.A3 chapter close of UX34 (2026-12-30, iteration 711)
Full gate PASSED on the first run; RELEASE 1 = UX34 installer (from 433a35a); NOT READY: OI-830, OI-831, OI-832, OI-842, OI-829, OI-841. OPEN 23 -> 33.

## 13.415 UX35.A1 nothing to add up is no number, Min and Max of a text column (2026-12-30, iteration 712)
OI-830, OI-831, OI-832, OI-842 FIXED; OI-844 opened (rank 4). Task check: fast + sample. OPEN 33 -> 30.

## 13.416 UX35.A2 changing the type of a visual keeps the wells (2026-12-31, iteration 713)
OI-841 FIXED (bf89e6b); OI-829 reverted and OPEN (950d008 parked); OI-845, OI-846 opened (rank 4). Task check: fast + sample. OPEN 30 -> 31.

## 13.417 UX35.A3 chapter close of UX35 (2026-12-31, iteration 714)
Full gate PASSED on the first run; test build UX35 from 4b2658e, RELEASE 1 stays UX34; UX35 NOT READY: OI-829. OI-847 opened (rank 5). OPEN 33 -> 32.

## 13.418 UX36.A1 card pick not merged; old values came from the test driver (2026-12-31, iteration 715)
OI-829 OPEN (c768ae8 parked, review NOT PASS twice); OI-848, OI-849 opened (rank 4). Task check green, nothing merged. OPEN 32 -> 34.

## 13.419 UX36.A2 chapter close, documents only (2026-12-31, iteration 716)
No gate, build or sweep (OI-829 not merged). UX36 NOT READY: OI-829. OPEN 32 -> 34; release 1 stays UX34; check list driven on a copy of release 1.

## 13.420 UX37.A1 the card shows the picked Min, Max or Distinct count (2026-12-31, iteration 717)
OI-829 FIXED 10c79ca (task check: fast + sample, review PASS); OI-850 (rank 3) and OI-851 (rank 4) opened. No full gate, no build.

## 13.421 UX37.A2 chapter close (2026-12-31, iteration 718)
Gate PASSED on dc35d8d, installer UX37 built, one audit fix round (dc35d8d). NOT READY: OI-850. OPEN 34 -> 35; release 1 stays UX34.

## 13.422 UX38.A1 charts, gauge, KPI and filled map show the pick; two wrong averages fixed (2026-12-31, iteration 719)
OI-852, OI-853 FIXED (237ba99, d4962a8); OI-850 cut to table, scatter, bubble map; OI-854 to OI-857 opened. Task check: fast + sample, review PASS in round 2. No full gate, no build.

## 13.423 UX38.A2 a table shows the pick (2026-12-31, iteration 720)
MERGED 2cd74c5: OI-850 cut to scatter and bubble map; OI-858, OI-859 opened. Task check: fast + sample, review PASS; one fix round (13 older test pins). No full gate, no build.

## 13.424 UX38.A3 scatter and bubble map show the pick (2027-01-02, iteration 721)
MERGED b0cb3a2: OI-850 FIXED; OI-860, OI-861, OI-862 opened. Task check: fast + sample, review PASS; one fix round (1 old test pin). No full gate, no build.
